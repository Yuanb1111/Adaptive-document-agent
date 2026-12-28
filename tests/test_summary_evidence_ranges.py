"""Semantic summary declarations do not carry model-computed source coordinates."""
from copy import deepcopy
import json
from threading import Event
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from adaptive_document_agent.agent.summary_protocol import (
    SummaryReadBatch, TextBatch, compile_ranges, fragment_ref, source_payload,
)
from adaptive_document_agent.agent.summary_read_binding import bind_reading
from adaptive_document_agent.agent.summary_reader import _read_batch
from adaptive_document_agent.models import DocumentPage, DocumentProfile, ParsedDocument, PipelineResult
from adaptive_document_agent.models.summary import SummaryReview
from adaptive_document_agent.services.llm import LLMGateway
from adaptive_document_agent.services.summary_source import source_blocks
from adaptive_document_agent.services.summary_validation import reading_errors
from adaptive_document_agent.services.summary_value_binding import publication_value_errors, value_errors
from tests.test_exhibit_evidence_budget import strict_gateway


OBSERVED = 'Regional sales reached USD17 million in 2022.'
FUTURE = ('Regional sales are projected to reach USD34 million by 2028, '
          'representing a growth rate of 12% from 2022 to 2028.')
WRAPPED = ('Regional  sales are\nprojected to reach\nUSD34 million by 2028,\n'
           'representing a growth rate of 12% from 2022 to\n2028.')


def operand(subject, raw, period, role='reported', original=None):
    return dict(subject=subject, source_subject=original or subject, value_text=raw,
                period_text=period, role=role)


MEASURED = [operand('Regional sales', 'USD17 million', '2022')]
FORECAST = [operand('Regional sales', 'USD34 million', 'by 2028', 'forecast'),
            operand('growth rate', '12%', 'from 2022 to 2028', 'forecast')]


def fixture(source=WRAPPED, evidence=FUTURE, text=FUTURE, links=FORECAST, page=None):
    result = PipelineResult(document=ParsedDocument(document_id='source', sha256='hash',
        safe_filename='original.pdf', page_count=1, pages=[page or DocumentPage(page_number=1, text=source)]),
        profile=DocumentProfile())
    blocks = source_blocks(result, [1])
    block, = blocks
    part = dict(block_id=block.id, first_ref=fragment_ref(block, 1),
                last_ref=fragment_ref(block, len(block.text.splitlines())), title='Operations',
                reading_note='The statement covers a defined geographic market.', role='content',
                facts=[dict(label='Sales', text=text, evidence=evidence, value_links=deepcopy(links))])
    return result, blocks, dict(parts=[part])


def bind(case):
    result, blocks, raw = case
    packet = SummaryReadBatch.model_validate_json(json.dumps(raw))
    located = compile_ranges(packet, blocks)
    parts, errors = bind_reading(located, blocks, result, {})
    if errors:
        raise ValueError('; '.join(errors))
    return parts[0].facts[0]


@pytest.mark.parametrize("native", [True, False])
def test_owned_quote_error_uses_one_semantic_reread_without_completing_the_page(native):
    source = "The reported balance fell at the end of"
    quote = source + " the next quarter."
    result, blocks, bad = fixture(source, quote, quote, [])
    bad["parts"][0]["last_ref"] = "before_next"
    corrected = deepcopy(bad)
    corrected["parts"][0].update(facts=[], reading_note="The statement continues outside this excerpt.")
    gateway = strict_gateway(bad, corrected)
    gateway.settings = gateway.settings.model_copy(update={"stop_on_first_error": False})
    with (patch.object(LLMGateway, "replays_responses", False),
          patch.object(gateway, "supports_strict_schema", return_value=native)):
        outcome = _read_batch(gateway, result, blocks, Event())
    assert not outcome.error and len(gateway.client.calls) == 2
    first, second = outcome.audit["attempts"]
    assert first["submitted"] == bad and first["source_reread_requested"]
    assert "literal location" in first["errors"][0]
    assert second["submitted"] == corrected and not second["errors"]
    part, = outcome.parts
    fact, = part.facts
    assert fact.evidence_only and fact.source_quote == part.source_text == source
    assert "next quarter" not in fact.text


@pytest.mark.parametrize("stop", [False, True])
@pytest.mark.parametrize("source,quote", [
    ("The report covers multiple locations.", "The report covers every location."),
    ("Sites closed. Sites closed.", "Sites closed."),
])
def test_repeatedly_unlocatable_or_nonunique_quotes_cannot_become_evidence(stop, source, quote):
    result, blocks, bad = fixture(source, quote, quote, [])
    gateway = strict_gateway(bad, bad, bad)
    gateway.settings = gateway.settings.model_copy(update={"stop_on_first_error": stop})
    with patch.object(LLMGateway, "replays_responses", False):
        outcome = _read_batch(gateway, result, blocks, Event())
    assert outcome.error and not outcome.parts
    assert len(outcome.audit["attempts"]) == len(gateway.client.calls) == (1 if stop else 2)
    assert all("literal location" in a["errors"][0] for a in outcome.audit["attempts"])


@pytest.mark.parametrize("gap", ["\n", "\r\n", "  \n   ", "\t\r\n  "])
def test_hyphenated_word_wrap_preserves_the_entire_original_range(gap):
    from adaptive_document_agent.services.summary_ranges import locate_range, line_bounds
    quote = 'Evidence-based checks use source-bound claims.'
    literal = quote.replace('-', '-' + gap)
    source = 'Prior text. ' + literal + '\nNext sentence.'
    scope = locate_range(source, quote)
    assert scope.text == source[scope.start:scope.end] == literal
    assert line_bounds(source, 4, scope) == (4, 6)
    assert bind(fixture(literal, quote, quote, [])).source_quote == literal


@pytest.mark.parametrize("source,claim", [
    ('Evidence- based', 'Evidence-based'),
    ('Evidence-\n\nbased', 'Evidence-based'),
    ('Evidence-\nbased', 'Evidencebased'),
    ('Evidence–\nbased', 'Evidence-based'),
    ('Evidence-\nbased Evidence-based', 'Evidence-based'),
    ('Evidence-\nbased Evidence-\nbased', 'Evidence-based'),
    ('The 2023-\n2024 results', 'The 2023-2024 results'),
    ('Reported -\n452', 'Reported -452'),
    ('Output y-\n2', 'Output y-2'),
    ('Evidence-\nbased.', 'Evidence-base'),
])
def test_hyphen_wrap_never_fuses_digits_changes_punctuation_or_picks_duplicate_text(source, claim):
    from adaptive_document_agent.services.summary_ranges import locate_range
    with pytest.raises(ValueError):
        locate_range(source, claim)


def test_only_physical_reader_may_introduce_positions():
    schema = SummaryReadBatch.wire_schema()
    assert schema == TextBatch.model_json_schema()
    for key in ('source_line', 'start_line', 'end_line', 'source_start', 'source_end'):
        assert key not in json.dumps(schema)
    assert set(schema['$defs']['ScopedFact']['required']) == {'label', 'text', 'evidence', 'value_links'}
    _, blocks, raw = fixture()
    payload, = source_payload(blocks)
    assert ''.join(fragment for _, fragment in payload['fragments']) == WRAPPED
    assert len(set(ref for ref, _ in payload['fragments'])) == len(WRAPPED.splitlines())
    raw['parts'][0]['facts'][0]['value_links'][0]['source_line'] = 3
    for contract in (SummaryReadBatch, TextBatch):
        with pytest.raises(ValidationError):
            contract.model_validate(raw)


@pytest.mark.parametrize('native', [True, False])
def test_both_gateway_routes_keep_the_exact_submission_and_the_resolved_evidence(native):
    result, blocks, raw = fixture()
    gateway = strict_gateway(deepcopy(raw))
    with (patch.object(LLMGateway, 'replays_responses', False),
          patch.object(gateway, 'supports_strict_schema', return_value=native)):
        outcome = _read_batch(gateway, result, blocks, Event())
    assert not outcome.error and len(gateway.client.calls) == 1
    assert len(outcome.audit['attempts']) == 1
    assert outcome.audit['attempts'][0]['submitted'] == raw
    assert 'source_line' not in str(gateway.client.calls)
    review = SummaryReview(document_id='source', document_sha256='hash',
                           source_pages=[1], source_blocks=blocks, parts=outcome.parts)
    loaded = SummaryReview.model_validate_json(review.model_dump_json())
    assert not reading_errors(loaded, result, complete_scope=False)
    fact = loaded.parts[0].facts[0]
    proof = fact.value_evidence
    assert proof.evidence == FUTURE and proof.scope.text == WRAPPED == proof.declared_quote
    assert all('source_line' not in link.model_dump() for link in proof.links)
    assert [v.source_line for v in proof.values] == [3, 4]
    assert [v.periods for v in proof.values] == [('2028',), ('2022', '2028')]
    for value in proof.values:
        assert value.role == 'forecast' and value.witness.forecast.text == 'projected'
        assert WRAPPED[value.source_start:value.source_end] == value.source_value
        for mark in (value.witness.period, value.witness.forecast, value.witness.subject,
                     value.witness.statement):
            assert WRAPPED[mark.start:mark.end] == mark.text
    assert not publication_value_errors(fact, [(loaded.parts[0], fact)], result)
    changed = fact.model_copy(update={'text': fact.text.replace('are projected to reach', 'reached')})
    assert publication_value_errors(changed, [(loaded.parts[0], fact)], result)


def test_same_line_outside_amount_cannot_complete_a_scoped_measurement():
    source = OBSERVED + ' ' + FUTURE
    proof = bind(fixture(source)).value_evidence
    assert proof.scope.start == len(OBSERVED)+1 and proof.declared_quote == FUTURE
    assert proof.values[0].source_start == source.index('USD34')
    with pytest.raises(ValueError):
        bind(fixture(source, FUTURE, OBSERVED+' '+FUTURE, MEASURED+FORECAST))


@pytest.mark.parametrize('kind', ['wrong_owner', 'reversed', 'prefix', 'suffix', 'duplicate',
                                  'invented', 'clipped', 'crossed', 'crossed_fragment'])
def test_scope_must_be_one_intact_original_passage_inside_the_owner(kind):
    source = WRAPPED + ('\n'+WRAPPED if kind == 'duplicate' else '')
    case = fixture(source)
    _, blocks, raw = case
    part = raw['parts'][0]
    fact = part['facts'][0]
    if kind == 'wrong_owner':
        part['block_id'] = 'other'
    elif kind == 'reversed':
        part['first_ref'], part['last_ref'] = part['last_ref'], part['first_ref']
    elif kind == 'prefix':
        part['first_ref'] = 'fake'
    elif kind == 'suffix':
        part['last_ref'] = 'fake'
    elif kind == 'invented':
        fact['evidence'] = FUTURE.replace('reach', 'exceed')
    elif kind == 'clipped':
        fact['evidence'] = FUTURE.split(' from')[0]
    elif kind == 'crossed':
        part['first_ref'] = fragment_ref(blocks[0], 2)
    elif kind == 'crossed_fragment':
        fact['evidence'] = FUTURE.replace('to reach ', '')
    with pytest.raises(ValueError):
        bind(case)


@pytest.mark.parametrize('field,value', [
    ('subject', 'Other income'), ('source_subject', 'growth rate'), ('period_text', 'by 2029'),
    ('role', 'reported'), ('role', 'unspecified'), ('value_text', 'USD33 million'),
])
def test_links_cannot_reinterpret_a_verified_quantity(field, value):
    case = fixture()
    case[2]['parts'][0]['facts'][0]['value_links'][0][field] = value
    with pytest.raises(ValueError):
        bind(case)


@pytest.mark.parametrize('before,after', [
    ('USD17', 'EUR17'), ('USD17', 'USD-17'), ('USD17', 'USD19'),
    ('million', 'billion'), ('2022', '2023'), ('Regional sales', 'Export sales'),
    ('million', 'million per unit'), ('reached', 'are forecast to reach'),
])
def test_even_internally_consistent_false_claims_are_blocked(before, after):
    text = OBSERVED.replace(before, after)
    link = {k:v.replace(before, after) for k,v in MEASURED[0].items()}
    if 'forecast' in after:
        link['role'] = 'forecast'
    with pytest.raises(ValueError):
        bind(fixture(OBSERVED, OBSERVED, text, [link]))


def test_repeated_amount_requires_a_unique_owner_not_the_first_string_match():
    other = OBSERVED.replace('Regional', 'Export')
    source = other + '\n' + OBSERVED
    chosen, = bind(fixture(source, source, OBSERVED, MEASURED)).value_evidence.values
    assert chosen.source_line == 2 and chosen.source_start == source.rindex('USD17')
    ambiguous = OBSERVED + '\n' + OBSERVED
    with pytest.raises(ValueError):
        bind(fixture(ambiguous, ambiguous, OBSERVED, MEASURED))
    with pytest.raises(ValueError):
        bind(fixture(OBSERVED, OBSERVED, OBSERVED + ' ' + OBSERVED, MEASURED*2))
    with pytest.raises(ValueError):
        bind(fixture(OBSERVED, OBSERVED, OBSERVED, []))


@pytest.mark.parametrize('attribute', ['period', 'forecast', 'subject', 'statement', 'source_line',
                                       'scope', 'source_value', 'evidence', 'links'])
def test_retained_witnesses_are_rederived_from_the_owned_source(attribute):
    case = fixture()
    fact = bind(case)
    proof = fact.value_evidence
    value, rate = proof.values
    if attribute in {'period', 'forecast', 'subject', 'statement'}:
        witness = value.witness
        cut = getattr(witness, attribute).model_copy(update={'start': 999})
        changed = value.model_copy(update={'witness':witness.model_copy(update={attribute:cut})})
        edits = dict(values=(changed, rate))
    elif attribute == 'scope':
        edits = dict(scope=proof.scope.model_copy(update={'end': 2}))
    elif attribute == 'links':
        edits = dict(links=())
    elif attribute == 'evidence':
        edits = dict(evidence=None)
    else:
        changed = value.model_copy(update={attribute:1 if attribute == 'source_line' else 'USD19 million'})
        edits = dict(values=(changed, rate))
    fact.value_evidence = proof.model_copy(update=edits)
    assert value_errors(fact, case[0], WRAPPED, 1)


@pytest.mark.parametrize('date', ['June 29, 2025', 'March 30, 2025', '2025'])
def test_calendar_endpoints_with_the_same_year_are_not_interchangeable(date):
    source = 'Regional sales reached USD17 million on June 30, 2025.'
    claim = source.replace('June 30, 2025', date)
    link = operand('Regional sales', 'USD17 million', date)
    with pytest.raises(ValueError):
        bind(fixture(source, source, claim, [link]))


def test_table_ownership_keeps_the_exact_headers_and_individual_cells():
    from tests.test_brief_table_geometry import _page
    page = _page()
    claim = 'Group margins were 11.2% and 22.8% in 2018 and 2019, respectively.'
    links = [operand('Group margins', raw, date, original='Group')
             for raw, date in [('11.2%', '2018'), ('22.8%', '2019')]]
    proof = bind(fixture(page.text, page.text.strip(), claim, links, page)).value_evidence
    assert [v.column for v in proof.values] == [2, 4]
    assert all(v.headers and v.table_id for v in proof.values)
    for value in proof.values:
        assert page.text[value.source_start:value.source_end] == value.source_value
    with pytest.raises(ValueError):
        bind(fixture(page.text, page.text.splitlines()[-1], claim, links, page))


def test_qualified_subject_and_local_reference_have_separate_physical_witnesses():
    source = ('The freight market in Canada, of which the market size reached '
              'USD17 million in 2022, grew steadily.')
    name = "Canada's freight market"
    wording = name + ' reached USD17 million in 2022.'
    link = operand(name, 'USD17 million', '2022', original='the market')
    value, = bind(fixture(source, source, wording, [link])).value_evidence.values
    assert value.witness.subject.text == 'the market'
    assert value.witness.qualified_subject.text == 'freight market in Canada'
    other = source.replace('freight market in Canada', 'freight market in Norway')
    with pytest.raises(ValueError):
        bind(fixture(other, other, wording, [link]))


def test_claim_cannot_turn_a_truncated_prediction_into_a_historical_result():
    source = 'Analysts forecast that regional sales will reach USD17 million in 2022.'
    cut = source.split('that ')[1]
    with pytest.raises(ValueError):
        bind(fixture(source, cut, OBSERVED, MEASURED))


def test_legacy_value_ref_must_touch_an_operand_and_cannot_choose_between_equivalent_candidates():
    from tests.test_summary_value_binding import read, link
    source = 'Regional sales\nreached\nUSD17 million in 2022.'
    links = [link('Regional sales', 'USD17 million', '2022', 1)]
    review, _, errors = read(OBSERVED, source, 1, links)
    assert not errors
    proof = review.parts[0].facts[0].value_evidence
    assert proof.links[0].source_line == 1 and proof.values[0].source_line == 3
    assert read(OBSERVED, source, 1, [dict(links[0], source_line=2)])[2]
    assert read(OBSERVED, OBSERVED + ' ' + OBSERVED, 1, links)[2]
