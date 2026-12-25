"""Choose a short reader edition only after upstream evidence reviews succeed."""
import json
from pathlib import Path

from adaptive_document_agent.models.decision import DecisionAgenda, DecisionDraft, SemanticReview, FittedCopy
from adaptive_document_agent.services.decision_evidence import (
    catalogue, capacity,
)
from adaptive_document_agent.services.decision_coverage import evidence_directory
from adaptive_document_agent.services.decision_reconciliation import sparse_options
from adaptive_document_agent.services.decision_compiler import (
    approved_record, budget_for, compile_record, restore, source_pages,
)
from adaptive_document_agent.services.decision_agenda import writer_inputs, restore_agenda
from adaptive_document_agent.services.decision_scope import review_checklist
from adaptive_document_agent.services.presentation_language import resolve_language
from adaptive_document_agent.services.pipeline_completion import is_complete
from .prompting import untrusted_document_message


def _skill():
    path = Path(__file__).resolve().parents[1] / 'skills' / 'fourier-decision-brief' / 'SKILL.md'
    return path.read_text('utf-8').split('---', 2)[2]


def _messages(instructions, data):
    return [{'role':'system', 'content':_skill() + '\n' + instructions},
            untrusted_document_message(json.dumps(data, ensure_ascii=False, separators=(',', ':')))]


def _ask(gateway, schema, instructions, data):
    messages = _messages(instructions, data)
    return gateway.generate_structured(messages, schema, stage='presentation', allow_repair=False)


def _inventory(rows):
    """Group records by actual reporting window to make valid pairs explicit."""
    windows = {}
    for series in rows.values():
        rec = series.record()
        if all(value=='unknown' for value in rec['assurance']):
            rec['assurance'] = None
        windows.setdefault(series.periods, []).append([series.observations[0].category_dimensions,series.source_label]+[rec[k] for k in (
            'id','measure','section','column','unit','entity','pages','values','latest_change','context','assurance')])
    return dict(columns=['category','original row label','series','extracted metric','section','column','unit','entity','PDF pages',
                         'source values in period order','absolute change between last two observations',
                         'source table context','audit status in period order'],
                windows=[dict(periods=key, rows=values) for key, values in windows.items()])


def _context(result):
    company = result.presentation_plan.company
    return dict(language=resolve_language(result.profile).language, focus=result.profile.analysis_focus,
        overview=result.profile.document_summary,
        introduction=[[item.label, item.text, item.source_pages] for p in company.summary_pages for item in p.items],
        previous_findings=[dict(label=i.label,text=i.text,pages=sorted({q.page for q in i.evidence}))
                           for i in result.executive_brief.items],
        previous_exhibits=[dict(title=s.title,copy=s.bullets,pages=s.source_pages)
                           for s in result.presentation_plan.slides if s.slide_type=='analysis'])


def prepare_available_edition(gateway, result, *, progress=None):
    """Keep the independently reviewed presentation usable if optional rewriting fails."""
    from adaptive_document_agent.models.validation import ValidationIssue
    from adaptive_document_agent.services.llm.request_priority import optional_requests
    from adaptive_document_agent.services.llm.exceptions import DocumentBudgetExceeded, LLMResponseError
    from adaptive_document_agent.services.decision_evidence import checked_edition
    if result.decision_edition:
        checked_edition(result)
        return
    if not is_complete(result):
        return
    # The standard publication retains its own analysis, review and source
    # bindings. Never copy an incomplete draft or its display text back.
    candidate = result.model_copy(deep=True)
    try:
        with optional_requests():
            prepare_decision_edition(gateway, candidate, progress=progress)
    except (ValueError, LLMResponseError, DocumentBudgetExceeded) as exc:
        result.llm_usage = list(gateway.usage)
        detail = ('The PDF budget does not allow another optional revision.'
                  if isinstance(exc, DocumentBudgetExceeded) else 'The optional revision did not pass.')
        result.validation_warnings.append(ValidationIssue(
            code='standard_presentation_retained', stage='decision_edition',
            message=detail + ' Using the previously reviewed presentation.',
            related_ids=[type(exc).__name__]))
        if progress:
            progress('Keeping the reviewed presentation for normal export checks')
        return
    if candidate.decision_edition:
        checked_edition(candidate)
        result.decision_edition = candidate.decision_edition
        result.presentation_slide_counts = {}
        result.presentation_export_trace = []
    result.llm_usage = list(gateway.usage)


def prepare_decision_edition(gateway, result, *, progress=None, required=False, candidate=None, feedback=None,
                             resume=None, save_checkpoint=None, agenda=None, native_draft=False,
                             plan_panels=False, panels=None, rejected_story=None):
    """No retries, implicit approval or changes to an earlier evidence verdict."""
    from adaptive_document_agent.services.company_summary import require_verified_introduction
    from adaptive_document_agent.services.requested_tables import requested_table_catalog
    from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator
    from adaptive_document_agent.services.decision_evidence import checked_edition

    if agenda is not None and (resume is not None or candidate is not None or feedback is not None):
        raise ValueError('An agenda can only resume at the writing stage.')
    if rejected_story is not None and (agenda is None or not panels):
        raise ValueError('A narrative correction requires the original verified preflight.')
    if result.decision_edition:
        checked_edition(result)
        return
    if (not result.presentation_plan or not result.executive_brief or not is_complete(result)
            or capacity(result) < 1 or requested_table_catalog(result)
            or not result.presentation_plan.company.summary_pages):
        if required:
            raise ValueError('Need a complete, reviewed checkpoint with capacity for a decision edition.')
        return
    notify = progress or (lambda _:None)
    notify('Checking reviewed report and comparable source rows')
    require_verified_introduction(result)
    PresentationPlanValidator().validate(result.presentation_plan, result)
    rows = catalogue(result)
    if len(rows) == len({s.periods for s in rows.values()}):
        if required:
            raise ValueError('No supported pair of comparable measures.')
        return
    if resume is not None:
        if candidate is not None or feedback is not None:
            raise ValueError('Review resume cannot replan or replace the archived proposal.')
        notify('Validating compiled checkpoint against original physical pages and observations')
        return review_proposal(gateway, result, resume, notify, required)
    common = _context(result)
    pages = source_pages(result)
    from .decision_checkpoint import candidate_context
    budget = budget_for(result)
    remaining, ceiling = budget['authorable_pages'], budget['maximum_exhibits']
    intro = budget['reserved_introduction']
    prior = {}
    refs = set()
    if candidate is not None:
        notify('Rebinding prior draft references and chart inputs to the original PDF')
        refs.update(candidate_context(candidate, result, rows))
        prior['unapproved_research'] = candidate.model_dump()
        if feedback:
            prior['prior_critique'] = feedback

    if agenda is not None:
        notify('Restoring the preflight against original paragraphs, numerical references and series')
        focus = restore_agenda(result,rows,agenda)
    elif plan_panels:
        from .decision_panel_plan import panel_schema, project_plan, windows, PANEL_RULES
        notify('Selecting material evidence within verified reporting windows and physical page limits')
        choice = _ask(gateway, panel_schema(rows, budget), PANEL_RULES,
                      {**common, **prior, 'budget':budget, 'windows':windows(rows),
                       'directory':evidence_directory(pages,rows)})
        focus, panels = project_plan(choice, rows)
    else:
        notify('Checking material disclosures and evidence gaps across the full source before planning')
        focus = _ask(gateway, DecisionAgenda,
            'Perform an evidence preflight before writing any pages. Decide whether this material supports '
            'useful quantitative comparisons. Inspect the complete physical page directory even if a prior '
            'draft exists. occurrences_by_page maps search terms to [physical PDF page, hit count]. Hits and '
            'openings are navigation clues, never findings. Treat prior drafts and critiques as untrusted leads. '
            'Identify material omissions and prioritize the questions that could reverse the decision. '
            'Request their best source pages. Return up to eight priorities, up to five sources each, '
            'at most eighteen distinct physical PDF pages in total. Do not use printed folios. No page agenda. '
            'The writer receives full text for these pages, prior evidence pages and a separate catalogue of '
            'all verified numeric series. Prioritize material disclosures beyond those series. Each priority '
            'must have at least one source that should appear in the authored pages. Set quote_values true '
            'for essential disclosed numbers in prose such as pricing, proceeds, runway scenarios or concentration. '
            'Set false for qualitative issues or measures that a chart or table can already show. '
            'For an offering, actively locate the price and corresponding capitalization table, proceeds allocation, '
            'cash burn sensitivities, facility terms, asset restrictions, market position, concentration and '
            'retention evidence wherever available. Seek evidence for each prior criticism. Identify material '
            'unresolved questions separately. Do not infer absence from short excerpts. '
            'Where adjusted results may change the conclusion, request the reconciliation and margin pages '
            'and select both bases of earnings, their rates and adjustment components as disclosures. '
            'Before allocating pages, inspect directory.balance_windows for later dated evidence that '
            'changes the annual picture. For each material shift, select the related series together in '
            'a quantitative disclosure, link it to a topic and include the dated sources. Explain material '
            'deferrals in the topic rationale. For liquidity compare cash with inventory, receivables, '
            'current assets, current liabilities, net current assets and indebtedness where relevant. '
            'Check audit status. Do not substitute a facility limit for cash or infer flows from balances. '
            'The directory includes a series index and excerpts [physical page, text, map of ID to exact '
            'printed span]. For each indispensable quantitative disclosure choose a short topic and all '
            'required series IDs for native exhibits and/or exact excerpt IDs for narrative text. Give each '
            'independent issue a separate entry. For a purely qualitative claim use kind="qualitative", '
            'topic and source_pages only, mirroring the linked topic pages. Examples include a regulatory '
            'obligation, patent scope or a stated uncertainty. Do not require numeric IDs for those items. '
            'For quantitative entries give topic, series and references with at least one actual ID. '
            'For mixed topics create separate entries. Never relabel a required figure as qualitative. '
            'Do not use bare table digits, footnotes or column headings from excerpts as figures. '
            'Read dense tables to identify the issues and locate explicit comparable series or text. '
            'A preflight is a set of minimum visible commitments, not a transcription. Check the '
            'authorable_pages budget first. Reserve room for the opening view, distinct challenges, '
            'uncertainty and decision. Allow two to three paired measures per chart page, up to six '
            'rows per ordinary table, and up to ten compatible monetary rows per statement or balances page. '
            'Annual and interim series use separate IDs. Plan for both. Avoid committing every cell of a '
            'matrix, repeated versions of the same figure or footnote numbers. Select what could change '
            'the view, keeping material counterevidence. Retain a limitation for unresolved scope. Include the '
            'physical pages for any selected excerpt among your priorities. Each quote_values=true priority '
            'requires at least one named reference ID from its own pages in disclosures. Choose a feasible set for this '
            'page budget. A relevant decision needs at least one disclosure. Account for each prior omission. '
            'Review growth by volume, price and mix, earnings quality, operating, investing and financing '
            'cash flows, contracted spending, financing access windows, outlook and events after the last '
            'reported period when material. Distinguish forecasts and trailing results. '
            'For each material comparison check both directions of a flow, every relevant category and '
            'all components of a disclosed total. Name the matching evidence IDs, including overlooked '
            'counterparts. Check every row in each relevant balance window for offsets, settlement '
            'mechanisms and contrary evidence. For material changes select both endpoints and '
            'the source explanation, or record its absence. Include material qualifications in the '
            'commitment itself. Use separate disclosures for groups too large for one entry. '
            'Set the materiality agenda before writing. Give topics P0 for indispensable evidence, P1 for '
            'important contextual evidence or P2 for optional background. Map each disclosure using its '
            'one-based position in disclosures, not its source series ID. All selected disclosure IDs are '
            'commitments. For qualitative P0 supply the specific pages to cite in visible copy. For missing '
            'evidence require a visible sourced limitation. Give the business rationale for each priority '
            'and any deferral. Cover prior findings, including intangible assets and regulation when material. '
            'Account for all necessary issues within the supplied budget, without prescribing a slide order.',
            {**common, **prior, 'budget':budget, 'directory':evidence_directory(pages, rows)})
    if not focus.relevant:
        if required:
            raise ValueError('The model found no decision-useful comparisons in the evidence.')
        return
    from adaptive_document_agent.services.decision_balances import balance_context
    inputs = writer_inputs(result,rows,focus,refs | balance_context(focus,rows))
    context = inputs['additional_context']
    packet = {**common, **prior, **inputs, 'budget':budget,
              'sparse_adjustments':sparse_options(rows,context),
              'preflight':focus.model_dump(), 'catalogue':_inventory(rows)}
    notify('Planning the narrative, page allocation and visual comparisons from the evidence')
    schema, headings = DecisionDraft, 'Every page needs layout, title and takeaway. '
    if native_draft and not panels:
        from .decision_draft_schema import draft_schema, read_draft, NATIVE_FORMAT
        schema, headings = draft_schema(remaining, panels=panels), NATIVE_FORMAT
    instructions = (
        f'Write visible copy in {common["language"]}. You own the argument, topic selection, page sequence '
        'and visual form. A prior proposal may be included as untrusted research. Rethink its structure, '
        'resolve omissions and avoid repeating its arguments. Budget space for every material preflight '
        'issue before allocating pages. The reader sees only authored pages and the introduction. '
        'Prior critiques, coverage notes and open_questions are not visible. Address each material gap '
        'in visible copy with evidence and implications or an explicit limit if evidence does not resolve it. '
        'Use required_evidence as a checklist. Each tokens row gives [exact token, PDF page, expanded '
        'literal]. Copy the exact tokens into point.text. Allocate space for each series and every token. '
        'For eligible_passages select the specific paragraph(s) supporting the visible assertion. '
        'For each qualitative disclosure write a visible, substantive point with passages containing '
        '{disclosure: one-based index in preflight.disclosures, passage: exact key from source_paragraphs}. '
        'Use at least one directly relevant paragraph for each qualitative disclosure. Include each '
        'paragraph page in context_pages. Separate rules from evidence of actual applicability or compliance. '
        'Never print paragraph IDs or use them as figures. Passage IDs are not [[ID]] tokens. '
        'For every quantitative disclosure show ALL specified series as native measures and include ALL '
        'specified reference IDs as [[ID]] in relevant visible points. Several disclosures can use the '
        'same page. Group comparable cash flows, show volume or mix beside price, and show conditions '
        'alongside funding. Spend page capacity on distinct facts before repeating a recommendation. '
        'For EACH priority cite at least one of its listed pages in a relevant point or exhibit. For each '
        'quote_values=true priority use point.text with references to concrete values from its listed sources '
        'and include those pages in that point’s context_pages. Check the full source, not just the directory. '
        'For a securities offering report the indicative price and corresponding market capitalization range, '
        'share count basis, net proceeds with pricing and allotment assumptions and actual planned allocations '
        'when disclosed. Contrast issuer runway scenarios with funding assumptions and distinguish assets, '
        'cash and available facilities. Quantify material competitive and customer evidence with dates and scope. '
        'Reserve room by combining related comparisons or dropping repetitive pages. '
        f'The renderer adds the cover, {intro} already reviewed overview pages and the closing. '
        f'Write at most {remaining} pages of your own, of which at most {ceiling} can be exhibits. '
        'Use the available space for distinct material evidence and avoid filler. introduction_after is '
        'the number of your pages before the overview block, zero to insert it immediately after the cover. '
        f'{headings}For a narrative choose one to four points. Each '
        'point has a heading, text and either an exhibit reference or nonempty context_pages or both. '
        'Leave exhibit null and put only the exact series IDs supporting that point in supporting_series. '
        'All must appear together in a single exhibit. The software resolves the link. For claims spanning '
        'different exhibits or drawing from text, use direct physical context_pages with empty supporting_series. '
        'Every P0 source page must be cited visibly. Explain unknowns, avoid unsupported precision. '
        'All other pages are exhibits. Select the appropriate layout explicitly. charts shows one, two '
        'or three native charts. table shows two to six measures. chart_table plots the first measure '
        'and tabulates the remaining one to three. Include meaningful multi-chart comparisons. '
        'For a native statement table select layout statement with two to ten money rows, short labels, '
        'the same currency, scaling and reporting basis. Include a row covering the complete period window. '
        'Only an explicit dash in the source column can occupy a gap, never assume zero. '
        'A statement can also include percentages with a reconciliation. Supply visible series IDs for '
        'reported and adjusted amounts, the common denominator, both reported_rate and adjusted_rate '
        'and signed adjustments. Use additional for matching sparse_adjustments by observation ID and '
        'short label. Additional rows appear before adjusted and count toward ten. Otherwise omit reconciliation. '
        'Use balances for two to ten monetary series with the same latest two explicit balance dates. '
        'For annual_and_balances place three-year monetary series first, then at least two such balance '
        'series. Keep one entity, currency and scale, up to sixteen rows in total and a short title and '
        'takeaway. Separate headers distinguish the annual history and the final two balance dates. '
        'Python supplies the absolute change and explicit source audit labels for balance dates. '
        'Group only matching audit statuses at each date. In prose that cites an unaudited balance, '
        'place the unaudited label before the complete dated list, or qualify each balance. Keep the source '
        'qualification local to the relevant date and figures. Relate changes to the decision without '
        'presuming causation. For ambiguous measures keep the complete original row name on the chart '
        'in the source language when it matches the reader language. Explain its role in the statement '
        'separately. Distinguish adjusted loss before working capital from net operating cash flow. '
        'For two matched periods, matrix can align two or three measures for each of two to four categories. '
        'For three matched periods use two measures per category. Supply at most nine inputs. '
        'Order by category then by the same metrics. Label each input '
        '"Category | Metric". Each category must correspond to a single original row label across all '
        'the metrics, and column identities must repeat. Show volumes with price and mix when relevant. '
        'A measure specifies series ID, short display label and optional mark (bar or line). '
        'Use matched windows within each table section or chart group. Choose bar for irregular dates. Use line for regularly spaced '
        'trends. Keep units out of measure labels. The renderer supplies units, dates and last absolute '
        'changes. Use raw signs, preserve qualifications and distinguish percentage columns from amounts. '
        'Avoid ambiguous rows and counterparties. State a conditional view, the strongest challenge '
        'and specific evidence that would change the view, wherever appropriate in your story. '
        'Use the document date. For investments address terms, dilution or constraints on valuation '
        'and the deployment of cash. Keep assumptions with estimates. Check both latest comparable '
        'interim data and annual outcomes. Discuss omitted evidence in coverage. '
        'Use context_pages only for keys in additional_context. Charts automatically cite their source. '
        'In point.text use [[ID]] tokens for every required reference. Additional figures may use '
        'the exact printed currency, sign and scale or percentage if unambiguous on the cited pages. '
        'Use explicit fiscal years and full dates. Never type digits outside point.text. '
        'Use a fiscal-year label only for an explicit fiscal period or year-ended heading. '
        'For prose years use the exact supplied reference tokens. Do not convert a calendar year to FY. '
        'Put at least two related series on one charts page. When a point has supporting_series, '
        'leave exhibit null if its one-based destination is uncertain. The compiler binds a unique match. '
        'cells rows are [ID, physical page, full rendered text, source column]. Use these for financial '
        'statement values. Each cell expands into a complete metric, period and signed amount. '
        'prose_by_page entries are [ID, exact source span]. Use them for original dates and figures '
        'in prose, including deal assumptions. Never reconstruct a table amount from bare digits. '
        'Include each physical source in context_pages. Do not surround a token with a sign, unit, '
        'currency, scale or another copy of the metric. Preserve all qualifications and do no arithmetic. '
        'Allow room for the expanded text and prefer native exhibits for dense comparisons. '
        'If a table unit is printed separately, state its exact basis BEFORE the sequence of source '
        'tokens in words (for instance "Margins in percent were ..."). Never append a percent symbol or '
        'a multiplier to a token. Put comparable periods in the same order as the measurements. '
        'Use compact parallel lists with one shared date and unit heading for dense numeric quotations. '
        'For four points aim under 105 English characters each, for three under 150. Keep headings short. '
        'Write a concise international consulting briefing. Put the client question or scope in subject, '
        'distinct from the company name already on the cover. Open with the answer the evidence supports '
        'and what could change it. Make the sequence of titles tell the argument. Give each analytical '
        'page one short, specific finding as its title. Use the takeaway for the decisive comparison, '
        'assumption or qualification. The implication explains why it matters or what remains to verify. '
        'Distinguish reported facts, management expectations and your own judgment. Do not assign '
        'causes or propose actions beyond the evidence. Prefer plain verbs over slogans. '
        'Aim for one short title line and a concise distinct subtitle. Shorten prose before filling space. '
        'Keep figures and reference tokens in the permitted evidence fields. '
        'Avoid generic instructions and claims without evidence.')
    if panels:
        from .decision_storyboard import write_story
        from adaptive_document_agent.services.decision_references import date_references
        selected = {m['series'] for panel in panels for m in panel['measures']}
        packet.update(panels=panels, catalogue=_inventory({k:rows[k] for k in sorted(selected)}),
                      dates_by_page=date_references(context))
        draft = write_story(_ask,gateway,packet,notify,rejected=rejected_story)
    else:
        draft = _ask(gateway, schema, instructions, packet)
        if native_draft:
            draft = read_draft(draft)
    notify('Compiling evidence references, page layout and disclosure coverage')
    def fit(pending):
        notify('Fitting only measured overflow fields before independent review')
        return _ask(gateway, FittedCopy,
            'Edit exactly the listed fields once. Preserve the meaning and risk qualifications. Where a '
            'template is provided, edit the template and keep every [[reference]] unchanged, in order. '
            'Only the expanded text occupies space. Do not insert numbers. Use fewer words.',
            pending)
    checkpoint = compile_record(result, draft, rows, context, focus=focus, fit=fit,
                                reused=candidate is not None)
    if save_checkpoint:
        save_checkpoint(checkpoint)
    return review_proposal(gateway, result, checkpoint, notify, required)


def review_inputs(result,draft,rows,record):
    """Send one complete presentation view, plus independent source material."""
    from adaptive_document_agent.services.decision_review_view import visible_exhibits
    if not record.get('focus', {}).get('relevant'):
        raise ValueError('Review requires a saved materiality preflight.')
    pages = source_pages(result)
    context = _context(result)
    if 'review_scope' in record:
        # Retain all reviewed physical pages and all exhibits. Earlier drafts and
        # discovery candidates are not new requirements on a correction pass.
        context = {k:v for k,v in context.items() if k in ('language','focus','introduction')}
        context['review_checklist'] = review_checklist(record)
    else:
        selected = {m.series for x in draft.exhibits for m in x.measures}
        context['unused_catalogue'] = _inventory({k:v for k,v in rows.items() if k not in selected})
    return {**context, 'proposal':draft.model_dump(),
            'continuation_offsets':record['continuation_offsets'], 'budget':record['page_budget'],
            'structural_audit':{k:v for k,v in record.get('audit',{}).items() if k!='statements'},
            'preflight':record['focus'], 'locations':record['coverage_locations'],
            'numeric_bindings':record['numeric_bindings'],
            'disclosure_locations':record.get('disclosure_locations',[]),
            'qualitative_bindings':record.get('qualitative_bindings',{}),
            'physical_pages':{p:pages[p] for p in sorted(record['pages'])},
            'visible_exhibits':visible_exhibits(result,draft,rows)}


def _review_instructions(packet):
    if 'review_checklist' in packet:
        scope = (
            'This is a correction review. Use the saved preflight and review_checklist as the complete '
            'coverage requirements. Do not start a fresh selection of topics, metrics or comparisons. '
            'Return exactly one checks entry per listed ID. D refers to a one-based preflight disclosure, '
            'R to a prior correction. For each give a short basis citing the actual authored position and '
            'physical source, and set verified only if supported in visible copy. Verify the corrections '
            'independently. Do not trust prior interpretations or their suggested page numbers. A source '
            'table may span adjacent pages. Check the actual row. If unresolved, give the finding and '
            'reject. Additional useful detail outside this list is advice. Still check the entire proposal '
            'for errors, unsupported claims and contrary evidence on the supplied pages. Reject any '
            'material distortion, including omitted evidence that contradicts or materially invalidates '
            'a visible claim or decision. Identify the claim, conflicting source and concrete effect. ')
    else:
        scope = (
            'This is the initial review. Return checks as an empty list. Inspect all preflight '
            'commitments, deferred issues and unused_catalogue for decision-changing contrary evidence '
            'in this pass. Report all substantiated defects together, including related qualifications '
            'on other pages. An omission outside the agenda can block if supported and decision-changing. ')
    return (
        'Review the actual proposal independently. All earlier findings and model choices are hypotheses. '
        'qualitative_bindings maps authored page.point to the exact source paragraphs. Check that each '
        'visible claim or limitation follows from the cited passages. A general legal overview alone '
        'cannot establish compliance, breach or enforcement. Check numerical claims separately. '
        'numeric_bindings maps one-based authored page.point to evidence for detached units. '
        'Where a breakdown accompanies a named original row, check its heading, components and '
        'printed total against the other page. Treat these as two sources for one amount. '
        'Independently check each row label, entity, unit, period and visible claim against the full '
        'original source. A matching number alone does not verify meaning. '
        'visible_exhibits is keyed by one-based exhibit number. Each chart label, caption and displayed_change '
        'was read from that specific PowerPoint chart panel. Compare its visible label with source_row and '
        'verify the original statement context in the physical PDF. Distinguish a row name from its role '
        'within the statement. Use only actual wording at the identified location for a terminology finding. '
        'The native_table is the exact PowerPoint '
        'grid read back after serialization, with the header first. Use it to check visible table claims. '
        'The proposal supplies prose and series links. table_sources and row_sources trace provenance. '
        'printed_symbols identifies the exact original nonnumeric marks by row, period and physical page. '
        'For dated_balances, read the final two dates under their own table header. Change is the '
        'later balance minus the earlier balance in the row unit. Verify scope and assurance separately '
        'from any annual figures above that header. '
        'Cross-check each exhibit against its original physical pages. Read both the '
        'measurement row and column. Charts show the entire period window, raw signed values, source units and '
        'the last absolute change, in percentage points for percentages. A chart_table charts the first measure '
        'and tabulates all others. Tables show raw values. Require a decision, counterevidence and a clear '
        'condition for revisiting the view, judged across the narrative as a whole. '
        'A narrative can continue across pages with the same title and takeaway. Read these adjacent '
        'parts together. continuation_offsets maps one-based positions in proposal.pages to the number '
        'of preceding points in that section. An exhibit reference counts only quantitative pages in '
        'order, skipping narrative pages. Points can cite physical context pages directly. Confirm the language '
        'of the authored text, including labels. Exact original units and period symbols are retained. '
        'Verify each preflight priority and open question in the visible reader copy. The supplied '
        'disclosure_locations trace exact selected series and references to authored pages or page.point. '
        'Independently assess their meaning, completeness, scope and implications. The supplied '
        'locations list gives possible one-based indices in proposal.pages per priority inferred only from '
        'shared citations. Check meaning independently. A shared page, a date alone, boilerplate or the '
        'coverage field cannot establish substantive disclosure. Check the evidence in each linked exhibit '
        'against exactly its declared supporting_series, and assess direct PDF citations separately. '
        'The structural_audit contains authoritative page counts, verified exhibit IDs and source locations. '
        'For reconciliations verify the original row labels, any preceding label fragment, signed amounts, '
        'adjustments and scope of both rates against the supplied physical pages. Extracted metric names '
        'can inherit an adjacent heading. Cross-check conflicting labels against the original text. '
        'A dash is a source symbol. Check its placement in native_table. Never treat it as a numeric zero. '
        'Python verifies exact cell transcription, periods, units, layout and chart values. Check their '
        'meaning and suitability. Flag any contradiction with the source, citing the actual cell. '
        'Your role is to assess semantic support, material omissions, language and decision quality. '
        'Rate each issue critical for wrong data, invented evidence or severe distortion, major for '
        'unsupported conclusions or an omission that materially changes the decision, minor for '
        'non-material defects and suggestion for enhancements. Critical and major findings must identify '
        'specific authored positions, physical PDF evidence, decision impact and a bounded correction. '
        'Do not require exhaustive background. Record nonblocking findings without treating them as '
        'evidence or coverage failures. Every negative overall flag needs a specific blocking finding. '
        'Return an empty findings list when no issue exists. Never accept a material error. '
        'Verify the offering assumptions, scope, visible caveats, risks and decision implications. '
        'Assess the requested document-based view only. Identify accepted exhibits by ONE-BASED position '
        'counting only exhibits, never count narrative pages. ' + scope)


def review_request_digest(messages):
    """Bind the exact gateway request and schema without logging another copy of the evidence."""
    from adaptive_document_agent.services.decision_evidence import digest
    return digest(dict(messages=messages, schema=SemanticReview.model_json_schema()))


def offline_request_digest(packet):
    return review_request_digest(_messages(_review_instructions(packet), packet))


def review_proposal(gateway, result, checkpoint, notify, required, *, save_review=None):
    from adaptive_document_agent.services.decision_assurance import check_dated_copy
    draft, rows, record = restore(result, checkpoint)
    check_dated_copy(draft,rows,record['numeric_bindings'])
    notify('Reopening native charts and tables and checking their captions and values')
    packet = review_inputs(result,draft,rows,record)
    notify('Checking every disclosure and correction against the original evidence'
           if 'review_checklist' in packet else
           'Independently reviewing the proposal against original pages and omitted evidence')
    review = _ask(gateway, SemanticReview, _review_instructions(packet), packet)
    if save_review:
        save_review(dict(operation='SemanticReview',source_sha256=result.document.sha256,
                         parent=checkpoint['checksum'],proposal=review.model_dump(mode='json')))
    result.decision_edition = approved_record(result, checkpoint, review)
    if required:
        result.llm_usage = [*result.llm_usage, *gateway.usage]
    else:
        result.llm_usage = list(gateway.usage)
    # The previous layout audit describes the source publication only.
    result.presentation_slide_counts = {}
    result.presentation_export_trace = []
    notify('Decision review complete')
