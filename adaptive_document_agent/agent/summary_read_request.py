"""Bounded format recovery and page locators for introductory reading calls."""
from adaptive_document_agent.services.llm.exceptions import LLMStructuredOutputError, LLMTransportError
from .summary_protocol import compile_ranges, schema_for, uses_scopes


class SummarySourceBindingError(ValueError):
    """A typed response failed the physical source checks, before fact validation."""


def reading_failure_kind(error, audit):
    if isinstance(error, LLMTransportError):
        return 'provider'
    if isinstance(error, LLMStructuredOutputError) and error.response.usage and error.response.usage.finish_reason == 'length':
        return 'truncated'
    def repairs(value):
        if isinstance(value, dict):
            if 'format_repair' in value:
                yield value['format_repair']
            for child in value.values():
                yield from repairs(child)
        elif isinstance(value, list):
            for child in value:
                yield from repairs(child)
    return 'format' if any(r.get('status') in {'failed', 'disabled'} for r in repairs(audit)) else 'evidence'


def reading_request(gateway, messages, schema, blocks, cancelled, record, *, whole_batch=False, result=None):
    scoped = uses_scopes(gateway)
    if scoped:
        schema = schema_for(gateway, blocks if whole_batch else None,
                            starts_only=whole_batch and len(blocks) > 1)
    response = _request(gateway, messages, schema, blocks, cancelled, record)
    if not scoped:
        return response
    record['submitted'] = response.model_dump(mode='json')
    try:
        return compile_ranges(response, blocks, whole_batch_audit=record if whole_batch else None,
                              result=result if whole_batch else None)
    except ValueError as exc:
        record['errors'] = [str(exc)]
        if getattr(getattr(gateway, 'settings', None), 'stop_on_first_error', False):
            gateway.record_validation_failure(dict(validation='summary_reading',
                source_pages=sorted({b.page for b in blocks}), errors=record['errors']))
            raise
        if not whole_batch:
            raise
        raise SummarySourceBindingError(str(exc)) from exc


def _request(gateway, messages, schema, blocks, cancelled, record):
    metadata = {'source_page_start': min(b.page for b in blocks),
                'source_page_end': max(b.page for b in blocks)}
    try:
        return gateway.generate_structured(messages, schema, stage='presentation',
            allow_repair=False, cancelled=cancelled, request_metadata=metadata)
    except LLMStructuredOutputError as exc:
        diagnostic = record.setdefault('format_repair', {})
        diagnostic.update(error=str(exc), validation_detail=str(exc.__cause__ or exc),
                          raw_response=exc.response.text)
        if exc.response.usage and exc.response.usage.finish_reason == 'length':
            diagnostic['status'] = 'truncated'
            raise
        if getattr(getattr(gateway, 'settings', None), 'stop_on_first_error', False):
            diagnostic['status'] = 'disabled'
            raise
        try:
            from .summary_read_fact_format import repair_fact_lists
            response = repair_fact_lists(gateway, exc, messages, schema, cancelled, metadata, diagnostic)
            if response is None:
                response = gateway.repair_structured_output(exc, schema, stage='presentation',
                    cancelled=cancelled, request_metadata=metadata, diagnostics=diagnostic)
        except Exception as failure:
            diagnostic.update(status='failed', repair_error=str(failure),
                              repair_validation_detail=str(failure.__cause__ or failure))
            raise
        diagnostic['status'] = 'repaired'
        return response
