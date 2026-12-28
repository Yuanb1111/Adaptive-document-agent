"""Spare continuation slides and lossless pagination after the last content edit."""
import pytest

from adaptive_document_agent.agent.compact_summary import SummarySynthesisDraft, expand_compact
from adaptive_document_agent.agent.summary_draft_protocol import SummaryDraftProtocolError
from adaptive_document_agent.agent.summary_group_compression import overflow_groups
from adaptive_document_agent.agent.summary_layout_choices import layout_choices
from adaptive_document_agent.agent.summary_layout_feedback import compression_binding_errors
from adaptive_document_agent.agent.summary_layout_repair import paginate_draft
from adaptive_document_agent.models.summary_display import SummaryDisplay
from adaptive_document_agent.services.summary_native_capacity import native_summary_capacity
from tests.test_summary_compression_v145 import DraftClient, compression_fixture


@pytest.mark.parametrize("counts,limit,expected", [
    ([2, 2, 2], 4, [0, 2]),
    ([2, 2, 2], 5, [0]),
    ([2, 2, 2], 6, []),
    ([3, 2, 3], 5, [0, 1]),
    ([3, 1, 1], 4, []),  # Neither single-slide rewriting nor reserving two slides is appropriate.
    ([2, None, 2], 4, []),
])
def test_spare_slides_preserve_whole_groups_with_highest_measured_pressure(counts, limit, expected):
    _, _, _, original, _ = compression_fixture()
    draft = SummarySynthesisDraft.model_validate(original.model_dump())
    groups = [dict(current_physical_slides=count, one_slot_excess_inches=load)
              for count, load in zip(counts, [1, 4, 3], strict=True)]
    assert overflow_groups(draft, dict(groups=groups), limit) == expected


def revised_case():
    _, review, catalog, original, packed = compression_fixture()
    draft = SummarySynthesisDraft.model_validate(original.model_dump())
    revised = SummarySynthesisDraft.model_validate(packed.model_dump())
    for item in revised.pages[0].items:
        item.text = " ".join([item.text] * 6)
        item.meaning_refs[0].summary_quote = item.text
    return review, catalog, draft, revised


@pytest.mark.parametrize("decision", ["inline", "keep"])
def test_new_copy_has_one_measured_boundary_choice_without_further_rewriting(decision):
    review, catalog, draft, revised = revised_case()
    assert not layout_choices(revised, catalog, review, expand_compact)
    calls = []

    class Client(DraftClient):
        def generate_structured(self, messages, schema, **kwargs):
            calls.append(schema.__name__)
            if schema.__name__ == "SummaryBoundaryChoice":
                assert list(schema.model_fields) == ["group_0"]
                return schema(group_0=decision)
            return super().generate_structured(messages, schema, **kwargs)

    audit = {}
    args = Client(draft, revised), draft, catalog, review, [], audit, expand_compact, SummarySynthesisDraft
    if decision == "keep":
        with pytest.raises(SummaryDraftProtocolError, match="repair exhausted"):
            paginate_draft(*args)
    else:
        fitted, pages = paginate_draft(*args)
        assert len(pages) == review.max_intro_slides == 1
        assert native_summary_capacity(pages[0]) == (1, True)
        assert not compression_binding_errors(fitted, revised, catalog)
        item, = fitted.pages[0].items
        assert item.display.fit_body
        assert item.text == " ".join((old.label + ": " if i else "") + old.text
                                     for i, old in enumerate(revised.pages[0].items))
        assert item.meaning_refs == [ref for old in revised.pages[0].items for ref in old.meaning_refs]
    assert calls == ["SummaryLayoutPages", "SummaryLayoutPages", "SummaryBoundaryChoice"]
    choice = audit["layout_attempts"][2]["lossless_layout_choice"]
    assert not choice["replacement_allowed"] and not choice["semantic_approval"]
    assert not any(item.display for item in revised.pages[0].items)


def test_measured_fit_does_not_override_a_deliberate_break():
    review, catalog, _, revised = revised_case()
    item = revised.pages[0].items[0]
    item.text = "Scheduling varies. " + item.text
    item.meaning_refs[0].summary_quote = item.text
    item.display = SummaryDisplay(break_after=["Scheduling varies."])
    assert not layout_choices(revised, catalog, review, expand_compact, fit_body=True)
