"""A rejected worker result cannot survive its enclosing selection's cache scope."""
import pytest

from adaptive_document_agent.agent.retained_category_scope import category_passages
from adaptive_document_agent.agent.retained_copy_review_parallel import review_owned_copy
from adaptive_document_agent.agent.retained_page_sources import writer_context
from adaptive_document_agent.agent.retained_selection_coverage import (
    SelectionCoverageError, review_selection_coverage,
)
from adaptive_document_agent.agent.retained_source_authoring_parallel import author_selected_pages
from adaptive_document_agent.utils.caching import DiskCache
from tests.test_retained_analysis_v216 import gateway
from tests.test_retained_category_scope import COPY, check, joint_draft


def reject_then_recheck(mock, run, error, message):
    with pytest.raises(error, match=message), mock.validated_cache_scope():
        run()
    with mock.validated_cache_scope():
        accepted = run()
    with mock.validated_cache_scope():
        assert run() == accepted
    assert len(mock.client.calls) == 2
    assert mock.client.calls[0] == mock.client.calls[1]
    assert [item["status"] for item in mock.usage] == ["success", "success", "app_cache_hit"]
    return accepted


def test_parallel_author_discards_well_formed_response_missing_category_decisions(tmp_path):
    result, context, draft = joint_draft()
    owner = draft.ordered_insight_ids[0]
    decision = next(d for d in draft.decisions if d.insight_id == owner)
    draft = draft.model_copy(update=dict(ordered_insight_ids=[owner], decisions=[decision]))
    packet, aliases = writer_context(context)
    packet.update(category_passages=category_passages(context), source_row_assurance={})
    rejected = dict(decision.page.model_dump(), category_checks=[])
    corrected = dict(rejected, category_checks=[check([owner]).model_dump()])
    mock = gateway([rejected, corrected])
    mock.cache = DiskCache(tmp_path)
    mock.settings.stop_on_first_error = True

    def author():
        return author_selected_pages(mock, result, packet, aliases, [], "", draft, {})

    accepted = reject_then_recheck(mock, author, ValueError, "Missing category decisions")
    item, = accepted.decisions[0].page.source_context
    assert item.description == COPY


def test_parallel_reviewer_discards_rejected_coverage_verdict(tmp_path):
    result, context, draft = joint_draft()
    owner = draft.ordered_insight_ids[0]
    scope = dict(context, copy_review_ids=[owner])
    mock = gateway([
        dict(accepted=False, reason="Missing scope.", page_issues=[
            dict(insight_id=owner, reason="Missing ticket limitation.")]),
        dict(accepted=True, reason="Synthetic cache check only."),
    ])
    mock.cache = DiskCache(tmp_path)
    mock.settings.stop_on_first_error = True

    def review():
        return review_owned_copy(scope, draft, result, context,
            lambda own, current: review_selection_coverage(mock, own, draft, current))

    reject_then_recheck(mock, review, SelectionCoverageError, "Missing ticket limitation")
