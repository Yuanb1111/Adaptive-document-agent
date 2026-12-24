"""A calendar annotation never establishes an amount, and a pointer never covers prose."""
from copy import deepcopy

import pytest

from adaptive_document_agent.agent.summary_protocol import SummaryReadBatch, compile_ranges, fragment_ref
from adaptive_document_agent.agent.summary_read_binding import bind_reading, line_coverage, reconcile_layout
from adaptive_document_agent.agent.summary_time_annotations import calendar_annotations
from adaptive_document_agent.models.summary import SummaryReview
from adaptive_document_agent.services.summary_validation import reading_errors
from tests.test_summary_evidence_ranges import fixture, operand, bind, MEASURED, OBSERVED


TEXT = ("The field-\nwork station (科學\n站) opened in 2016. "
        "The wetland centre opened in 2019, and is expected to operate for the next four to six years.")
LINKS = [operand("station", "2016", ""), operand("wetland centre", "2019", ""),
         operand("wetland centre", "four to six years", "for the next four to six years", "forecast")]


def read(result, blocks, raw, *, targeted=False):
    submitted = deepcopy(raw)
    packet = SummaryReadBatch.model_validate(raw)
    response = compile_ranges(packet, blocks)
    audit = {}
    parts, errors = bind_reading(response, blocks, result, audit)
    parts = reconcile_layout(parts, blocks, audit, targeted=targeted)
    review = SummaryReview(document_id=result.document.document_id, document_sha256=result.document.sha256,
                           scope_ranges=[dict(start_page=1, end_page=1, reason="Full test passage")],
                           source_pages=[1], source_blocks=blocks, parts=parts)
    assert raw == submitted
    return review, errors + reading_errors(review, result), audit


def test_calendar_annotations_retain_only_literal_text_and_own_coordinates():
    case = fixture(TEXT, TEXT, TEXT.replace("\n", ""), LINKS)
    review, errors, audit = read(*case)
    assert not errors
    part, = review.parts
    fact, = part.facts
    assert fact.evidence_only and fact.value_evidence is None and not part.bound_fact_indices
    assert fact.text == fact.source_quote == TEXT
    row, = audit['calendar_annotations']
    assert row['block_id'] == part.block_id and row['page'] == 1
    for note, link in zip(row["annotations"], LINKS, strict=True):
        span = note['span']
        assert TEXT[span['start']:span['end']] == span['text'] == link['value_text']
        assert note['declaration'] == link
    restored = SummaryReview.model_validate_json(review.model_dump_json())
    assert not reading_errors(restored, case[0])
    restored.parts[0].facts[0].source_quote = TEXT.replace("2016", "2017")
    assert reading_errors(restored, case[0])


def proposal(text=TEXT, links=LINKS):
    _, blocks, raw = fixture(text, text, text, links)
    return compile_ranges(SummaryReadBatch.model_validate(raw), blocks).parts[0].facts[0]


@pytest.mark.parametrize('mutate', [
    lambda links: links.reverse(),
    lambda links: links.pop(),
    lambda links: links.append(deepcopy(links[-1])),
    lambda links: links[1].update(value_text="2018"),
    lambda links: links[1].update(subject="station"),
    lambda links: links[1].update(source_subject="station", subject="station"),
    lambda links: links[0].update(period_text="in 2022"),
    lambda links: links[-1].update(role="reported"),
    lambda links: links[-1].update(period_text="over the next four to six years"),
])
def test_calendar_evidence_does_not_authorize_changed_missing_or_foreign_tags(mutate):
    links = deepcopy(LINKS)
    mutate(links)
    assert calendar_annotations(proposal(links=links), TEXT) is None


@pytest.mark.parametrize("suffix", [
    " Costs total EUR2 million.", " Its capacity is 2016 units.", " Rates rose 17%.",
    " A further 2016 visitors arrived.", " Other stations hosted 840 participants.",
    " Another station opened in 2016.", " It has five rooms.",
])
def test_numeric_claims_are_never_stripped_while_checking_dates(suffix):
    source = TEXT + suffix
    assert calendar_annotations(proposal(source), source) is None


def test_calendar_recovery_never_mends_a_number_or_an_ordinary_split_word():
    for original in ("20\n16", "20 16"):
        text = TEXT.replace("2016", original)
        assert calendar_annotations(proposal(), text) is None
    for edit in (TEXT.replace("station", "sta tion"), TEXT.replace("2016", "2017"), TEXT.upper()):
        assert calendar_annotations(proposal(), edit) is None
    assert calendar_annotations(proposal(TEXT.replace("in 2016.", "at 2016 metres.")),
                                TEXT.replace("in 2016.", "at 2016 metres.")) is None


def test_measured_claim_still_needs_its_original_proof():
    fact = bind(fixture(OBSERVED, OBSERVED, OBSERVED, MEASURED))
    assert not fact.evidence_only and fact.value_evidence.values[0].value_text == 'USD17 million'
    with pytest.raises(ValueError):
        bind(fixture(OBSERVED, OBSERVED, OBSERVED, []))


def parts_for(lines, owners):
    text = '\n'.join(lines)
    result, blocks, _ = fixture(text, text, text, [])
    b, = blocks
    rows = []
    for n, role in owners:
        rows.append(dict(block_id=b.id, first_ref=fragment_ref(b,n), last_ref=fragment_ref(b,n),
                         title="Scope", role=role, reading_note="The source labels this section.", facts=[]))
    return result, blocks, dict(parts=rows)


@pytest.mark.parametrize('pointer', ['See “Equipment” for details.', 'See page 34.', '请参阅《设备维护》。'])
@pytest.mark.parametrize('before', [True, False])
def test_a_single_omitted_pointer_next_to_the_declared_blank_preserves_both_lines(pointer,before):
    lines = ["Scope", *(["", pointer] if before else [pointer, ""]), "Method"]
    case = parts_for(lines, [(1,'heading'), (2 if before else 3,'reference'), (4,'heading')])
    review, errors, audit = read(*case)
    assert not errors and len(review.parts) == 3
    reference, = [p for p in review.parts if p.role == "reference"]
    assert (reference.start_line, reference.end_line) == (2, 3)
    assert reference.source_text == '\n'.join(lines[1:3]) + '\n'
    assert not reference.facts and not line_coverage(review.parts, case[1])[0]['missing_lines']
    event, = audit['layout_reconciliation']
    assert event['action'] == 'include_adjacent_pointer'
    assert event['original_lines'] == ([2, 2] if before else [3, 3])
    assert reconcile_layout(review.parts, case[1], {}) == review.parts
    assert read(*case, targeted=True)[1]


@pytest.mark.parametrize("text", [
    'See “Safety” if the device fails.', 'Repairs are required. See “Equipment”.',
    'See “Costs” for details. Revenue rose 10%.', 'See “Equipment”. See “Repairs”.',
    'The chapter describes maintenance.', 'See “Output 80%”.',
])
def test_no_missing_substantive_line_can_be_owned_as_navigation(text):
    case = parts_for(["Scope", "", text, "Terms"], [(1,'heading'), (2,'reference'), (4,'heading')])
    review, errors, _ = read(*case)
    assert errors and line_coverage(review.parts, case[1])[0]['missing_lines'] == [3]


@pytest.mark.parametrize("lines, owners", [
    (["See page 3.", "", "See page 4."], [(2,"reference")]),
    (["", "See page 4.", " "], [(1,"reference"),(3,"reference")]),
    (["", "See page 4.", "An unsupplied condition"], [(1,"reference")]),
    (["", "See page 4."], [(1,"layout")]),
    (["", "See page 4."], [(1,"reference"),(1,"reference")]),
])
def test_ambiguous_or_undeclared_navigation_remains_unassigned(lines, owners):
    case = parts_for(lines, owners)
    review, errors, _ = read(*case)
    assert errors and line_coverage(review.parts, case[1])[0]['missing_lines']
