"""Compile a reviewed outline into the application's ordinary fact and slide models."""

from adaptive_document_agent.models.chart import ChartPlan
from adaptive_document_agent.models.evidence import SourceEvidence
from adaptive_document_agent.models.presentation import CompanyProfile, PresentationPlan, PresentationSlide
from adaptive_document_agent.models.report import Insight, ReportPlan, ReportSection
from adaptive_document_agent.services.pipeline_completion import require_valid_evidence
from adaptive_document_agent.validation.presentation_plan_validator import PresentationPlanValidator

from .calls import by_key
from .category_exhibit import companion_observations, figure_observations, resolve_figure
from .comparison import EXCLUDED
from .display import display_content, markdown, visible_strings
from .reading import Reading, source_numbers
from .review import INSTRUCTIONS, fingerprint, submission
from .rows import row_choices, selected_rows
from .source_names import check_review_names
from .writer import check_identity, check_page, executive_brief


def _check_reviews(result, reading, rows):
    report = result.guided_report
    if not report or not report.identity:
        raise ValueError("Missing reviewed subject")
    if (sorted(n for n, p in reading.pages.items() if p.text.strip()) != report.scanned
            or any(p.table_extraction_status != "processed" for p in reading.pages.values())):
        raise ValueError("Original source reading or table extraction is incomplete")
    outline = report.outline
    by_key(report.routes, [s.key for s in [outline.sections[0], *outline.research]])
    if [page.key for page in report.pages] != [s.key for s in outline.sections[1:-1]]:
        raise ValueError("Research pages do not match the requested order")
    allowed = set(report.scanned)
    check_identity(report.identity, reading, allowed)
    for section, page in zip(outline.sections[1:-1], report.pages):
        check_page(section, page, reading, rows, allowed)
    documents = submission(result, reading, rows)
    digest = fingerprint(documents)
    roles = {r.role for r in report.reviews}
    if roles != INSTRUCTIONS.keys() or len(roles) != len(report.reviews):
        raise ValueError("Missing or repeated independent research review")
    cited = {n for d in documents.values() for n in d["pdf"]}
    for review in report.reviews:
        by_key(review.verdicts, documents)
        if review.role == "source":
            for verdict in review.verdicts:
                check_review_names(documents[verdict.key], verdict, lambda k: reading.passages[k].text)
        if (digest != review.digest or not all(v.accepted for v in review.verdicts)
                or not cited <= set(review.examined_pages) <= allowed):
            raise ValueError("Rejected, incomplete or stale research review")


def _lock(result):
    """Bind approvals to raw evidence, derived display, options and every model verdict."""
    evidence = result.model_dump(mode="json", include={
        "pipeline_version", "document", "profile", "observations", "insights", "charts",
        "presentation_plan", "report_plan", "executive_brief", "guided_report", "report_markdown",
    }, exclude={"guided_report": {"approval"}})
    exclusions = [w.model_dump(mode="json") for w in result.validation_warnings if w.code == EXCLUDED]
    if exclusions:
        evidence["comparison_warnings"] = exclusions
    return fingerprint(evidence)


def require_approved(result):
    """Also fail closed if an outline result is stripped of its audit during deserialization."""
    report = getattr(result, "guided_report", None)
    if report is None:
        plan = getattr(result, "presentation_plan", None)
        if plan and getattr(plan, "planning_origin", None) == "guided":
            raise ValueError("The research outline approval is missing")
        return
    if not report.approval or result.decision_edition or report.approval != _lock(result):
        raise ValueError("Research approval is incomplete or its evidence or wording changed")
    reading = Reading(result.document, report.scope, result.validation_warnings)
    _check_reviews(result, reading, row_choices(result.document, result.observations))


def publish(result, reading, rows):
    require_valid_evidence(result)
    _check_reviews(result, reading, rows)
    report = result.guided_report
    outline, identity = report.outline, report.identity
    cover, *body, appendix = outline.sections
    copy = display_content(report, reading, rows)
    cover_pages = sorted({reading.passages[k].page for k in identity.references})
    slides = [PresentationSlide(id=cover.key, title=identity.subject, slide_type="cover",
                                section_title=cover.title, source_pages=cover_pages)]
    company = CompanyProfile(name=identity.subject, identity_state="RESOLVED", source_pages=cover_pages,
                             field_source_pages={"name": cover_pages})
    charts, insights, sections = [], [], []
    for section, page in zip(body, report.pages):
        key = section.key
        pages = source_numbers(page, reading, rows)
        ids = []
        for i, point in enumerate(page.points, 1):
            references = reading.resolve(point.references)
            proofs = [SourceEvidence(page=p.page, text=p.text, extraction_method="digital_text", confidence=1)
                      for p in references]
            ids.append(f"{key}_{i}")
            insights.append(Insight(id=ids[-1], title=point.label, narrative=point.text,
                                   kind="reported_fact" if point.kind == "fact" else "interpretation",
                                   evidence=proofs))
        if section.kind == "introduction":
            company.one_line_description = page.headline
            company.field_source_pages["one_line_description"] = pages
            result.profile.document_summary = " ".join(p.text for p in page.points)
            result.profile.document_summary_pages = pages
        if section.kind == "synthesis":
            result.executive_brief = executive_brief(page, reading)
        selected = selected_rows(page, rows)
        oids = [o.id for row in selected for o in row.cells if o.id is not None]
        cids = []
        if page.figure:
            c = resolve_figure(page.figure, reading)
            extra = figure_observations(reading, page, c)
            oids = [o.id for o in extra]
            if set(oids).intersection(o.id for o in result.observations):
                raise ValueError("Repeated source figure observation ID")
            result.observations.extend(extra)
            ring = c.kind == "breakdown"
            cids.append("chart_" + key)
            charts.append(ChartPlan(id=cids[0], title=page.figure.title,
                chart_type="doughnut" if ring else "horizontal_bar", question=section.question,
                observation_ids=oids, source_pages=c.pages, series_dimension="category",
                printed_schedule_id=c.identifier if ring else "", x_axis_title="类别",
                y_axis_title="%" if ring else copy[key]["figure"]["unit"]))
            if other := copy[key]["figure"].get("companion"):
                parts = companion_observations(reading, page, c, other)
                second_ids = [o.id for o in parts]
                if set(second_ids).intersection(o.id for o in result.observations):
                    raise ValueError("Repeated comparison observation ID")
                result.observations.extend(parts)
                oids = [*oids, *second_ids]
                cids.append(f"chart_{key}_companion")
                charts.append(ChartPlan(id=cids[-1], title=other["title"], chart_type="horizontal_bar",
                    question=section.question, observation_ids=second_ids, source_pages=c.pages,
                    series_dimension="category", x_axis_title="类别", y_axis_title=other["unit"]))
        elif copy[key].get("pair") == "measures":
            from adaptive_document_agent.services.paired_layout import measure_kinds
            kinds = measure_kinds(copy[key]["grid"])
            for i, (choice, row, style) in enumerate(zip(page.rows, selected, kinds, strict=True)):
                cids.append("chart_"+key+("_companion" if i else ""))
                charts.append(ChartPlan(id=cids[-1], title=choice.label, chart_type=style,
                    question=section.question, observation_ids=[o.id for o in row.cells],
                    source_pages=[row.page], y_axis_title=row.unit))
        elif page.display == "chart":
            from adaptive_document_agent.services.guided_exhibits import planned_kind
            cids.append("chart_" + key)
            charts.append(ChartPlan(id=cids[0], title=page.headline, chart_type=planned_kind(copy[key]),
                question=section.question, observation_ids=oids,
                source_pages=sorted({r.page for r in selected}), y_axis_title=selected[0].unit))
        kind = {"introduction": "company_overview", "synthesis": "executive_summary",
                "evidence": "analysis" if selected or page.figure else "discussion", "risks": "risks",
                "conclusion": "data_quality"}[section.kind]
        slides.append(PresentationSlide(id=key, slide_type=kind, section_title=section.title,
            title=section.title, message=page.headline, insight_ids=ids, source_pages=pages,
            observation_ids=oids, chart_ids=cids, analytical_question=section.question,
            layout="data_overview" if page.display == "table" else "auto",
            selection_reason=section.question))
        sections.append(ReportSection(title=section.title, purpose=section.question, insight_ids=ids))
    slides.append(PresentationSlide(id=appendix.key, slide_type="appendix", title=appendix.title,
        source_pages=sorted({n for slide in slides for n in slide.source_pages})))
    result.charts, result.insights = charts, insights
    result.presentation_plan = PresentationPlan(title=outline.name, report_type=outline.name,
        planning_origin="guided", editorial_status="ready", company=company, slides=slides)
    result.profile.overview_title = identity.subject
    result.profile.entities = [identity.subject]
    result.profile.overview_points = [p.headline for p in report.pages]
    result.report_plan = ReportPlan(title=outline.name, sections=sections)
    result.report_markdown = markdown(copy)
    requirements = result.profile.report_requirements
    requirements.translation_language = outline.language
    requirements.copy_translations = {s: s for s in visible_strings(copy)}
    PresentationPlanValidator().validate(result.presentation_plan, result)
    report.approval = _lock(result)
