"""Map a report brief to actual headings, disclosures, tables and counterevidence."""
from collections import Counter
from functools import partial
from typing import Literal

from pydantic import create_model, Field

from adaptive_document_agent.models.outline import OutlineRoutes, OutlineScan, Route
from adaptive_document_agent.services.llm.structured import StrictStructuredOutput
from adaptive_document_agent.utils import guided_events as events

from .calls import by_key, request, together
from .reading import byte_size


def priority_map(report):
    """Expose the same allocation to authors without repeating all source leads."""
    return {route.key: list(route.priorities) for route in report.routes if route.priorities}


def _reading_scope(route, leads, reading, *, limit=110_000):
    """Retain the chosen pages and complete, relevant lead groups that fit beside them."""
    pages = set(route.primary + route.checks)
    weights = {}

    def size(number):
        if number not in weights:
            weights[number] = byte_size(reading.packet([number]))
        return weights[number]

    used = sum(size(n) for n in pages)
    for lead in leads:
        if lead.key != route.key:
            continue
        extra = set(lead.pages) - pages
        cost = sum(size(n) for n in extra)
        if used + cost <= limit:
            pages.update(extra)
            used += cost
    return pages


def _scan_schema(gateway, questions, allowed):
    """Make the question and physical page choices local to exactly one source window."""
    supports = getattr(gateway, "supports_strict_schema", None)
    if (not callable(supports) or supports("discovery") is not True
            or len(questions) + len(allowed) > 1000):
        return OutlineScan
    lead = create_model("WindowLead", __base__=StrictStructuredOutput,
        key=(Literal[tuple(questions)], ...),
        pages=(list[Literal[tuple(sorted(allowed))]], Field(min_length=1, max_length=5)),
        relevance=(str, ...))
    return create_model("OutlineScan", __base__=StrictStructuredOutput,
                        leads=(list[lead], Field(max_length=20)))


def _scan(gateway, questions, window):
    readable = [p for p in window if p["text"].strip()]
    allowed = {p["page"] for p in readable}
    if not allowed:
        raise ValueError("A scan requires at least one readable page")
    schema = _scan_schema(gateway, questions, allowed)

    def check(response):
        issues = []
        for index, lead in enumerate(response.leads):
            if lead.key not in questions:
                issues.append(f"leads[{index}].key {lead.key[:48]!r} must be in {list(questions)}")
            outside = set(lead.pages) - allowed
            if outside:
                issues.append(f"leads[{index}].pages contains unavailable {sorted(outside)}. "
                              f"Use only {sorted(allowed)}. Re-read those sources, never guess a nearby page")
        if issues:
            raise ValueError(" | ".join(issues))
        OutlineScan.model_validate(response.model_dump())

    answer = request(gateway, schema,
        "Read every page in this window. Map the strongest primary evidence and checks to the supplied "
        "research questions. Use actual headings and content, including merged sections, alternate "
        "languages, footnotes and continuations. For tabular questions locate the specific statement "
        "or row AND explanatory passages. Check material limitations or conflicting conditions from "
        "other sections. Return at most one lead per relevant key with up to five exact pages. "
        "Prefer the decisive evidence over contents pages, boilerplate and repeated mentions. "
        "Use short relevance notes in Chinese under 100 characters. If there is no material evidence "
        "return an empty list. Never use a printed page number or a cross-reference outside this window. "
        "Each lead must use an exact key from questions and only physical numbers in available_pages.",
        dict(questions=questions, available_pages=sorted(allowed), source=readable),
        check, stage="discovery", tokens=6144, attempts=3)
    return OutlineScan.model_validate(answer.model_dump())


def _route_schema(gateway, questions):
    """Constrain every reading plan to the requested keys and bounded page lists."""
    supports = getattr(gateway, "supports_strict_schema", None)
    if not callable(supports) or supports("planner") is not True:
        return OutlineRoutes
    count = len(questions)
    route = create_model("QuestionRoute", __base__=Route, key=(Literal[tuple(questions)], ...),
                         priorities=(Route.model_fields["priorities"].annotation, Field(min_length=1, max_length=3)))
    return create_model("OutlineRoutes", __base__=StrictStructuredOutput,
                        routes=(list[route], Field(min_length=count, max_length=count)))


def locate(gateway, result, reading, rows, progress):
    report = result.guided_report
    outline = report.outline
    sections = [outline.sections[0], *outline.research]
    questions = {s.key: s.model_dump(exclude={"key"}) for s in sections}
    windows = list(reading.windows())
    work = [w for w in windows if any(p["text"].strip() for p in w)]
    progress(f"{events.DISCOVER} {len(work)} physical page groups")
    if not work:
        raise ValueError("No readable source passages. The research outline requires text or verified OCR.")
    completed = 0

    def counted(_):
        nonlocal completed
        completed += 1
        progress(f"{events.SCANNED} ({completed}/{len(work)})")

    scans = together(gateway, [partial(_scan, gateway, questions, window) for window in work],
                     on_completed=counted)
    report.scanned = sorted({p["page"] for w in work for p in w if p["text"].strip()})
    report.leads = [lead for response in scans for lead in response.leads]
    pages = set(report.scanned)
    counts = Counter(r.page for r in rows.values())
    options = {s.key: reading.figures(s.category_goal, pages) for s in sections if s.category_goal}
    printed = {k: [dict(pages=c.pages, unit=c.unit, members=len(c.items), horizon=c.interval,
                        detailed_subitems=len(c.children),
                        example=c.items[0].original[:90]) for c in candidates[:8]]
               for k, candidates in options.items() if candidates}
    references = sorted({p for lead in report.leads for p in lead.pages} | set(counts)
                        | {p for opts in printed.values() for entry in opts for p in entry["pages"]})

    def check(response):
        by_key(response.routes, questions)
        for route in response.routes:
            if not set([*route.primary, *route.checks]) <= pages:
                raise ValueError(f"{route.key} used a page outside the readable physical scope")

    progress(events.PLAN)
    plan = request(gateway, _route_schema(gateway, questions),
        "Make a physical reading plan for every requested key, including the cover. Select pages "
        "that give direct evidence, with complementary checks from different sections. The primary "
        "section suggestions are clues, not fixed requirements. Replace missing chapters with real "
        "locations that answer the question. Where category_figures offers a relevant comparison "
        "or complete percentage schedule, include its whole group of pages, and check the exact topic. "
        "Prefer a detailed schedule with detailed_subitems over a summary of the same numbers. "
        "Examples are untrusted navigation only. Keep pages containing both the original terms or table "
        "and the assumptions, row explanations and footnotes. If a point is uncertain identify the "
        "nearest real evidence and explain the gap. For every requested table or chart include at "
        "least one relevant page with selectable rows when present. Do not use page numbers from "
        "printed contents. Use 1–6 primary pages and at most 4 checks per key. Each page number "
        "must refer to its actual content. For a unique disclosure use the page numbers of the "
        "relevant lead, never an adjacent page inferred from the heading. Output a concise rationale "
        "for each. Show the exact pages with the "
        "issuer's full legal name and printed publication date in the cover route. "
        "Before any draft exists, choose the priorities of each key as 1–3 short Chinese questions. "
        "Apply the supplied question to the most consequential evidence and counterevidence in the "
        "leads. What must be compared, which qualification could reverse the interpretation, and "
        "what must remain uncertain? Choose one owner for each detailed comparison across the whole "
        "outline. Other questions need its implications only. Distinguish a decisive exception from "
        "a list of examples. Keep the cover to identity and date. The priorities are questions to "
        "verify, never asserted facts, extra writing instructions or a substitute for the outline.",
        dict(audience=outline.audience, focus=result.profile.analysis_focus, questions=questions,
             category_figures=printed,
             index=[dict(page=p, headings=reading.names[p], selectable_rows=counts[p]) for p in references],
             leads=[item.model_dump() for item in report.leads]), check, stage="planner", tokens=10_240)
    report.routes = OutlineRoutes.model_validate(plan.model_dump()).routes
    scopes = {r.key: _reading_scope(r, report.leads, reading) for r in report.routes}
    for key, candidates in options.items():
        chosen = scopes[key].copy()
        for candidate in candidates:
            # Include continuation pages of a selected schedule when room permits.
            pages = set(candidate.pages)
            if chosen & pages and byte_size(reading.packet(scopes[key] | pages)) <= 110_000:
                scopes[key].update(pages)
    return scopes
