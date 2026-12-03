import io
import json

import pytest
from pptx import Presentation

from adaptive_document_agent.agent.retained_analysis import SELECTION_CODE
from adaptive_document_agent.agent.source_integration_review import review_supplementary_sources, resolved_source_check_ids
from adaptive_document_agent.models import ValidationIssue
from adaptive_document_agent.services.presentation_source_appendix import render_source_appendix, verify_exported_appendix
from adaptive_document_agent.services.source_appendix import source_passages
from tests.test_source_integration_v166 import fixture


def test_checked_appendix_preserves_source_and_native_links_after_serialization():
    from adaptive_document_agent.services.pptx_export import _resolve_template_path
    from adaptive_document_agent.services.presentation_summary import render_complete_summary
    from adaptive_document_agent.services.executive_brief import brief_items

    result, condition = fixture()
    result.validation_warnings.append(ValidationIssue(code=SELECTION_CODE, severity='info', stage='report',
        message=json.dumps({'chart_interpretation': True})))
    page = next(p for p in result.document.pages if p.page_number == 12)
    page.text += '\n\n' + ('The notice specifies further requirements. ' * 30) + ' from'
    source = source_passages(result)
    assert ''.join(v['text'] for v in source.values()) == page.text

    class Gateway:
        def generate_structured(self, messages, schema, **kwargs):
            if schema.__name__ == 'AppendixDispositions':
                return schema(sections=[dict(section_id='contracts', disposition='include',
                    reason='Early termination affects demand certainty.', references=['P12.1'],
                    conclusions=[dict(label='Contract risk', text=condition, references=['P12.1'])])])
            return schema(verdicts=[dict(section_id='contracts', accepted=True, reason='Condition is included.')])

    result.executive_brief = review_supplementary_sources(Gateway(), result, result.executive_brief)
    assert resolved_source_check_ids(result, result.executive_brief) == {'contracts'}
    deck = Presentation(_resolve_template_path())
    render_complete_summary(deck, 'Conclusion', brief_items(result))
    render_source_appendix(deck, result)
    from adaptive_document_agent.services.ppt_preflight import PresentationPreflight
    PresentationPreflight(deck).validate_and_sanitize()
    stream = io.BytesIO()
    deck.save(stream)
    verify_exported_appendix(stream.getvalue(), result)
    reopened = Presentation(io.BytesIO(stream.getvalue()))
    first = next(s for slide in reopened.slides for s in slide.shapes if s.name == 'source-verbatim:P12.1')
    first.text = 'Changed passage.'
    stream = io.BytesIO()
    reopened.save(stream)
    with pytest.raises(ValueError, match='complete original'):
        verify_exported_appendix(stream.getvalue(), result)
    audit = json.loads(result.validation_warnings[-1].message)
    audit['appendix']['bindings']['1'] = ['P12.2']
    result.validation_warnings[-1].message = json.dumps(audit)
    assert not resolved_source_check_ids(result, result.executive_brief)
