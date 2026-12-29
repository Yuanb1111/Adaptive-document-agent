"""Deterministic safety checks for AI-authored presentation plans."""

from collections import Counter
from functools import lru_cache
import re

from adaptive_document_agent.models import PipelineResult, PresentationPlan


class PresentationPlanValidator:
    """Reject plans that exceed scope or reference facts the pipeline did not retain."""

    _required_types = {"cover", "company_overview", "executive_summary", "data_quality", "appendix"}

    def validate(self, plan: PresentationPlan, result: PipelineResult) -> PresentationPlan:
        errors: list[str] = []
        from adaptive_document_agent.services.presentation_evidence import plan_calculation_catalog
        from .narrative_plan_validator import validate_narrative_plan
        from adaptive_document_agent.agent.retained_page_sources import (
            retained_context_citations, retained_context_dates, retained_context_day_counts)
        qualitative_pages = retained_context_citations(result)
        qualitative_dates = retained_context_dates(result, checked_citations=qualitative_pages)
        qualitative_day_counts = retained_context_day_counts(result, checked_citations=qualitative_pages)
        from adaptive_document_agent.agent.retained_page_sources import (
            bound_authored_context, bound_message_horizons, reported_context_bullet_positions)
        authored_context = bound_authored_context(result, plan) if plan.themes or qualitative_pages else {}
        reported_positions = reported_context_bullet_positions(result, plan, checked_context=authored_context)
        horizon_messages = bound_message_horizons(plan, authored_context)
        calculations = plan_calculation_catalog(result,plan) if any(s.calculation_ids for s in plan.slides) else {}
        errors.extend(validate_narrative_plan(plan, result, calculations, qualitative_pages=qualitative_pages,
                                              authored_context=authored_context))
        slide_ids = [slide.id for slide in plan.slides]
        if len(slide_ids) != len(set(slide_ids)):
            errors.append("slide IDs must be unique")

        type_counts = Counter(slide.slide_type for slide in plan.slides)
        for slide_type in sorted(self._required_types):
            if type_counts[slide_type] != 1:
                errors.append(f"the plan must contain exactly one {slide_type} slide")
        if type_counts["risks"] > 1:
            errors.append("the plan may contain at most one risks slide")

        expected_prefix = ["cover", "company_overview", "executive_summary"]
        actual_prefix = [slide.slide_type for slide in plan.slides[:3]]
        if actual_prefix != expected_prefix:
            errors.append("the first three slides must be cover, company_overview, and executive_summary")
        if plan.slides and plan.slides[-1].slide_type != "appendix":
            errors.append("the appendix slide must be last")
        if type_counts["data_quality"] == 1 and type_counts["appendix"] == 1:
            quality_index = next(index for index, slide in enumerate(plan.slides) if slide.slide_type == "data_quality")
            appendix_index = next(index for index, slide in enumerate(plan.slides) if slide.slide_type == "appendix")
            if quality_index > appendix_index:
                errors.append("data quality must appear before the appendix")
        slide_order = {
            "cover": 0,
            "company_overview": 1,
            "executive_summary": 2,
            "analysis": 3,
            "discussion": 3,
            "risks": 4,
            "data_quality": 5,
            "appendix": 6,
        }
        ranks = [slide_order[slide.slide_type] for slide in plan.slides]
        if ranks != sorted(ranks):
            errors.append("slide types do not follow the required narrative order")

        main_slide_count = sum(slide.slide_type != "appendix" for slide in plan.slides)
        # Page capacity must not discard a model-selected question. Count its
        # independently scoped continuations as one logical analysis section;
        # all per-page evidence, duplicate-scope and theme checks still apply.
        theme_ids = {theme.id for theme in plan.themes}
        continuations = Counter(slide.theme_id for slide in plan.slides
                                if slide.slide_type == "analysis" and slide.theme_id in theme_ids)
        logical_main_count = main_slide_count - sum(max(0, count - 1) for count in continuations.values())
        if logical_main_count > 18:
            errors.append("the main presentation may contain at most 18 planned slides")

        observation_by_id = {item.id: item for item in result.observations}
        insight_by_id = {item.id: item for item in result.insights}
        from .presentation_provenance import insight_inputs
        insight_observation_ids = insight_inputs(result)
        chart_by_id = {item.id: item for item in result.charts}
        valid_pages = set(range(1, result.document.page_count + 1))

        company_pages = {*plan.company.source_pages}
        from adaptive_document_agent.services.company_summary import validate_summary
        errors.extend(validate_summary(plan.company, result))
        company_pages.update(page for fact in plan.company.key_facts for page in fact.source_pages)
        company_pages.update(page for step in plan.company.value_chain for page in step.source_pages)
        company_pages.update(page for pages in plan.company.field_source_pages.values() for page in pages)
        if company_pages - valid_pages:
            errors.append("company profile contains source pages outside the document")
        company_has_content = any(
            value.strip()
            for value in (
                plan.company.name,
                plan.company.one_line_description,
                plan.company.industry,
                plan.company.headquarters,
                plan.company.listing_market,
                plan.company.track_record_period,
                plan.company.business_model,
            )
        ) or bool(plan.company.products or plan.company.application_areas or plan.company.segments
                  or plan.company.geographies or plan.company.key_facts)
        if company_has_content and not company_pages:
            errors.append("company profile content must cite at least one source page")
        from adaptive_document_agent.services.company_extractor import claims_company_identity_absent, is_generic_name
        if plan.company.name.strip() and not is_generic_name(plan.company.name) and company_pages:
            if claims_company_identity_absent(plan.company.one_line_description):
                errors.append("company overview contradicts the sourced company identity")
            cover_title = next((slide.title for slide in plan.slides if slide.slide_type == "cover"), plan.title)
            if claims_company_identity_absent(cover_title):
                errors.append("cover title contradicts the sourced company identity")
        for label, values in (
            ("products", plan.company.products),
            ("application_areas", plan.company.application_areas),
            ("segments", plan.company.segments),
            ("geographies", plan.company.geographies),
        ):
            normalized = [self._normalized_text(value) for value in values if value.strip()]
            if len(normalized) != len(set(normalized)):
                errors.append(f"company profile contains duplicate {label}")
        fact_labels = [self._normalized_text(item.label) for item in plan.company.key_facts if item.label.strip()]
        if len(fact_labels) != len(set(fact_labels)):
            errors.append("company profile contains duplicate key-fact labels")

        allowed_company_numbers = self._allowed_company_numbers(set(plan.company.source_pages) & valid_pages, result)
        company_fields_to_check = [
            ("one_line_description", plan.company.one_line_description),
            ("track_record_period", plan.company.track_record_period),
            ("business_model", plan.company.business_model),
            ("industry", plan.company.industry),
            ("headquarters", plan.company.headquarters),
            ("listing_market", plan.company.listing_market),
            ("offering_type", plan.company.offering_type),
            ("reporting_currency", plan.company.reporting_currency),
            *[(f"product {i+1}", p) for i, p in enumerate(plan.company.products)],
            *[(f"application {i+1}", a) for i, a in enumerate(plan.company.application_areas)],
            *[(f"segment {i+1}", s) for i, s in enumerate(plan.company.segments)],
            *[(f"geography {i+1}", g) for i, g in enumerate(plan.company.geographies)],
        ]
        for field_label, field_val in company_fields_to_check:
            if field_val.strip():
                field_key = next((key for prefix, key in (("product ", "products"),
                                  ("application ", "application_areas"),
                                  ("segment ", "segments"), ("geography ", "geographies"))
                                  if field_label.startswith(prefix)), field_label)
                field_pages = plan.company.field_source_pages.get(field_key)
                allowed = allowed_company_numbers
                if field_pages is not None:
                    if not field_pages:
                        errors.append(f"company profile field '{field_label}' must cite source pages")
                    allowed = self._allowed_company_numbers(set(field_pages) & valid_pages, result)
                claimed = self._numbers(field_val)
                unsupported = claimed - allowed
                if unsupported:
                    errors.append(f"company profile field '{field_label}' contains unsupported numeric claims: {sorted(unsupported)}")

        for fact in plan.company.key_facts:
            fact_pages = set(fact.source_pages) & valid_pages or (set(plan.company.source_pages) & valid_pages)
            allowed_fact = self._allowed_company_numbers(fact_pages, result)
            claimed_fact = self._numbers(fact.value)
            unsupported_fact = claimed_fact - allowed_fact
            if unsupported_fact:
                errors.append(f"company fact '{fact.label}' contains unsupported numeric claims: {sorted(unsupported_fact)}")

        has_charts = bool(result.charts)
        has_analysis_results = any(item.result is not None and item.evidence for item in result.analysis_results)
        comparable_observations = [item for item in result.observations if item.evidence and item.value is not None]
        has_comparable_obs = len(comparable_observations) >= 2
        has_analytical_evidence = has_charts or has_analysis_results or has_comparable_obs

        analysis_slides = [slide for slide in plan.slides if slide.slide_type == "analysis"]
        if has_analytical_evidence and not analysis_slides:
            errors.append("the plan must contain at least one analysis slide when analytical evidence is present")

        if has_charts:
            referenced_charts = {
                cid
                for slide in analysis_slides
                for cid in (*slide.chart_ids, *(c for b in slide.visual_blocks for c in b.chart_ids))
            }
            from adaptive_document_agent.services.presentation_source_cells import compact_source_table
            complete_table = False
            for slide in analysis_slides:
                table_ids = {oid for block in slide.visual_blocks if block.role == 'table'
                             for oid in block.observation_ids}
                if (table_ids <= observation_by_id.keys()
                        and compact_source_table([observation_by_id[oid] for oid in table_ids])
                        and any(set(c.observation_ids) <= table_ids for c in result.charts)):
                    complete_table = True
            if not any(cid in chart_by_id for cid in referenced_charts) and not complete_table:
                errors.append("the plan must reference at least one available chart in an analysis slide when charts exist")
        elif has_analytical_evidence:
            referenced_evidence = {
                oid
                for slide in analysis_slides
                for oid in (
                    *slide.observation_ids,
                    *slide.insight_ids,
                    *(o for b in slide.visual_blocks for o in b.observation_ids),
                    *(i for b in slide.visual_blocks for i in b.insight_ids),
                )
            }
            valid_evidence_ids = {*observation_by_id.keys(), *insight_by_id.keys()}
            if not any(eid in valid_evidence_ids for eid in referenced_evidence):
                errors.append(
                    "at least one analysis slide must reference an observation or insight when analytical evidence is present"
                )

        for slide in plan.slides:
            # "Net declined" does not name a measure and can conceal a loss
            # claim. Never allow the phrase to pass simply because another
            # metric on the slide has a supported downward trend.
            observation_ids = {
                *slide.observation_ids,
                *(identifier for block in slide.visual_blocks for identifier in block.observation_ids),
            }
            from .presentation_metric_binding import has_incomplete_net_movement, source_label_forms
            labels = {oid: list(source_label_forms(observation_by_id[oid].metric_original))
                      for oid in observation_ids if oid in observation_by_id
                      and len(re.findall(r'\w+', observation_by_id[oid].metric_original)) > 1}
            for text in (slide.title, slide.message, *slide.bullets):
                if has_incomplete_net_movement(text, labels):
                    errors.append(f"slide {slide.id} contains an incomplete net movement claim")
            insight_ids = {
                *slide.insight_ids,
                *(identifier for block in slide.visual_blocks for identifier in block.insight_ids),
            }
            chart_ids = {
                *slide.chart_ids,
                *(identifier for block in slide.visual_blocks for identifier in block.chart_ids),
            }
            unknown_observations = observation_ids - observation_by_id.keys()
            unknown_insights = insight_ids - insight_by_id.keys()
            unknown_charts = chart_ids - chart_by_id.keys()
            if unknown_observations:
                errors.append(f"slide {slide.id} references unknown observations: {sorted(unknown_observations)}")
            if unknown_insights:
                errors.append(f"slide {slide.id} references unknown insights: {sorted(unknown_insights)}")
            if unknown_charts:
                errors.append(f"slide {slide.id} references unknown charts: {sorted(unknown_charts)}")
            if set(slide.source_pages) - valid_pages:
                errors.append(f"slide {slide.id} contains source pages outside the document")
            if slide.slide_type == "discussion":
                report = result.guided_report
                if (not report or not any(p.key == slide.id and p.display == "text" for p in report.pages)
                        or not insight_ids or not slide.message.strip() or observation_ids or chart_ids
                        or any(i not in insight_by_id or not insight_by_id[i].evidence for i in insight_ids)):
                    errors.append(f"slide {slide.id} requires a source-bound qualitative discussion")
            if slide.slide_type in {"analysis", "risks"} and not (chart_ids or observation_ids or insight_ids):
                errors.append(f"slide {slide.id} has no retained evidence references")
            if slide.slide_type == "analysis":
                has_chart = bool(chart_ids or any(b.chart_ids for b in slide.visual_blocks))
                effective_obs = {*observation_ids, *(o for b in slide.visual_blocks for o in b.observation_ids)}
                has_table = slide.layout in {"data_overview", "table_plus_kpis", "chart_with_data"} and len(effective_obs) >= 2
                has_obs = len(effective_obs) >= 2
                has_blocks = any(b.chart_ids or len(b.observation_ids) >= 2 for b in slide.visual_blocks)
                if not (has_chart or has_table or has_obs or has_blocks) and not effective_obs:
                    errors.append(
                        f"analysis slide {slide.id} has insufficient data density: insight_ids alone do not justify "
                        "an analysis slide. Must include a chart, data table, at least 2 structured observations, "
                        "or a meaningful visual block."
                    )
            if slide.slide_type == "analysis" and not slide.message.strip():
                errors.append(f"analysis slide {slide.id} must state one message")
            if slide.slide_type == "analysis":
                for pattern in (
                    r"(?i)\bunaudited\s+analysis\b",
                    r"(?i)\btrend\s+and\s+related\s+measures\b",
                    r"(?i)\bevidence-?backed\s+comparison\b",
                    r"(?i)\bretained\s+reported\s+values\b",
                ):
                    if re.search(pattern, slide.title):
                        errors.append(
                            f"analysis slide {slide.id} has a generic blacklisted title: '{slide.title}'. "
                            "Titles must state the main supported takeaway or direction."
                        )
                        break
                block_titles = [b.title.strip().casefold() for b in slide.visual_blocks if b.title.strip()]
                if len(block_titles) > 1 and len(block_titles) != len(set(block_titles)):
                    errors.append(f"analysis slide {slide.id} has duplicate card/block titles: {block_titles}")
            if slide.slide_type in {"analysis", "risks"} and not slide.section_title.strip():
                errors.append(f"slide {slide.id} must provide a concise section_title")
            if len(chart_ids) > 3:
                errors.append(f"slide {slide.id} may contain at most three charts")
            for cid in chart_ids:
                overrides = {b.chart_type for b in slide.visual_blocks if cid in b.chart_ids and b.chart_type}
                if len(overrides) > 1:
                    errors.append(f"slide {slide.id} gives conflicting chart types for {cid}")
            for block in slide.visual_blocks:
                if block.role in {"kpi", "table", "commentary", "waterfall", "matrix", "horizon"} and block.chart_ids:
                    errors.append(f"slide {slide.id}: {block.role} blocks cannot contain charts")
                if block.role == "waterfall":
                    from adaptive_document_agent.services.presentation_waterfall import waterfall_data
                    try:
                        waterfall_data(block, observation_by_id)
                    except ValueError as exc:
                        errors.append(f"slide {slide.id}: {exc}")
                    if len(slide.visual_blocks) != 1 or chart_ids:
                        errors.append(f"slide {slide.id}: a waterfall requires its own evidence page")
                if block.role == "matrix":
                    from adaptive_document_agent.services.presentation_matrix import comparison_matrix
                    try:
                        comparison_matrix(block, observation_by_id)
                    except ValueError as exc:
                        errors.append(f"slide {slide.id}: {exc}")
                    if len(slide.visual_blocks) != 1 or chart_ids:
                        errors.append(f"slide {slide.id}: a comparison matrix requires its own evidence page")
                if block.role == "horizon":
                    from adaptive_document_agent.services.presentation_horizon import horizon_data
                    try:
                        horizon_data(block, observation_by_id, result.document)
                    except ValueError as exc:
                        errors.append(f"slide {slide.id}: {exc}")
                    item_pages = {page for item in block.horizon_items for page in item.source_pages}
                    if not item_pages <= set(slide.source_pages):
                        errors.append(f"slide {slide.id}: horizon source pages must be cited on the slide")
                    if len(slide.visual_blocks) != 1 or chart_ids:
                        errors.append(f"slide {slide.id}: a horizon comparison requires its own evidence page")
                if block.chart_type:
                    if block.chart_type == "table":
                        errors.append(
                            f"slide {slide.id} must use observation_ids for exact-data blocks instead of chart_type table"
                        )
                    for identifier in block.chart_ids:
                        chart = chart_by_id.get(identifier)
                        if chart and block.chart_type not in {*chart.available_chart_types, chart.chart_type}:
                            errors.append(
                                f"slide {slide.id} requests unsupported chart type {block.chart_type} for {identifier}"
                            )

            if slide.bullet_observation_ids:
                if len(slide.bullet_observation_ids) != len(slide.bullets):
                    errors.append(f"slide {slide.id}: bullet evidence must match the bullet count")
                if any((not ids and index not in reported_positions.get(slide.id,set()))
                       or not set(ids) <= set(slide.observation_ids)
                       for index,ids in enumerate(slide.bullet_observation_ids)):
                    errors.append(f"slide {slide.id}: bullet evidence must use retained slide observation IDs")
            referenced_pages: set[int] = set()
            referenced_observation_ids = set(observation_ids)
            for identifier in observation_ids:
                item = observation_by_id.get(identifier)
                if item:
                    referenced_pages.update(source.page for source in item.evidence)
            for block in slide.visual_blocks:
                if block.role == "horizon":
                    referenced_pages.update(page for item in block.horizon_items for page in item.source_pages)
            for identifier in insight_ids:
                referenced_pages.update(qualitative_pages.get(identifier, ()))
                item = insight_by_id.get(identifier)
                if item:
                    from adaptive_document_agent.services.source_citations import evidence_pages
                    referenced_pages.update(evidence_pages(item, [], document=result.document))
                    linked_ids = insight_observation_ids.get(identifier, [])
                    referenced_observation_ids.update(linked_ids)
                    referenced_pages.update(e.page for oid in linked_ids for e in observation_by_id[oid].evidence)
            for identifier in chart_ids:
                item = chart_by_id.get(identifier)
                if item:
                    referenced_pages.update(item.source_pages)
                    referenced_observation_ids.update([*item.observation_ids, *item.total_observation_ids])
                    for observation_id in [*item.observation_ids, *item.total_observation_ids]:
                        observation = observation_by_id.get(observation_id)
                        if observation:
                            referenced_pages.update(source.page for source in observation.evidence)
                        else:
                            errors.append(f"chart {identifier} references unknown observation {observation_id}")
                    from adaptive_document_agent.services.composition_data import uses_composition_data, composition_data
                    types = {item.chart_type, *(b.chart_type for b in slide.visual_blocks if identifier in b.chart_ids and b.chart_type)}
                    for chart_type in types:
                        if not uses_composition_data(item.model_copy(update={"chart_type": chart_type})):
                            continue
                        try:
                            composition_data(item.model_copy(update={"chart_type": chart_type}),
                                [observation_by_id[o] for o in item.observation_ids if o in observation_by_id],
                                [observation_by_id[o] for o in item.total_observation_ids if o in observation_by_id])
                        except ValueError as exc:
                            errors.append(f"chart {identifier}: {exc}")
            if (
                slide.slide_type != "company_overview"
                and referenced_pages
                and set(slide.source_pages) - referenced_pages
            ):
                errors.append(f"slide {slide.id} cites pages not supported by its retained references")
            if slide.slide_type in {"executive_summary", "analysis", "discussion", "risks"} and referenced_pages and not slide.source_pages:
                errors.append(f"slide {slide.id} must cite its retained evidence pages")

            if slide.slide_type in {"executive_summary", "analysis", "discussion", "risks"}:
                allowed_text_parts: list[str] = []
                for identifier in referenced_observation_ids:
                    item = observation_by_id.get(identifier)
                    if item:
                        from .presentation_numeric_evidence import observation_numeric_fields
                        allowed_text_parts.extend(observation_numeric_fields(item, include_context=True))
                for identifier in insight_ids:
                    item = insight_by_id.get(identifier)
                    if item:
                        allowed_text_parts.extend((item.title, item.narrative))
                # Each item is a separate source field. Joining them can turn
                # a grouped amount followed by a year ("341,055 2023") into
                # one false numeric token and hide the supported year.
                allowed_numbers = set().union(*(self._numbers(part) for part in allowed_text_parts))
                for identifier in insight_ids:
                    for context_date in qualitative_dates.get(identifier, ()):
                        allowed_numbers.update(self._numbers(context_date))
                for cid in slide.calculation_ids:
                    if cid in calculations:
                        calc = calculations[cid]
                        # These are separate numeric fields. Joining a raw
                        # negative rate and its rounded negative display makes
                        # the second minus look like a range separator.
                        allowed_numbers.update(self._numbers(str(calc["value"])))
                        allowed_numbers.update(self._numbers(calc["display"]))
                        # A bound signed change may be described as a positive
                        # magnitude ("declined by 1.3 pp" for a -1.3 pp delta).
                        # Preserve its signed value; directional validation below
                        # still checks the wording against the same input series.
                        if calc["kind"] in {"absolute_change", "yoy_absolute_change", "percentage_change", "yoy_percentage_change"}:
                            for token in self._numbers(calc["display"]):
                                magnitude = token.lstrip("-")
                                allowed_numbers.add(magnitude)
                                suffix = "%" if magnitude.endswith("%") else ""
                                allowed_numbers.add(f"{float(magnitude.rstrip('%')):g}{suffix}")
                block_titles = [re.sub(r"(?i)^(?:block|chart|panel)\s+\d+$", "", b.title.strip()) for b in slide.visual_blocks]
                from .source_label_numbers import without_source_label_annotations
                copies = {}
                if slide.slide_type == "analysis" and slide.insight_ids:
                    from .presentation_numeric_evidence import mask_finding_amounts
                    copies = mask_finding_amounts(slide, insight_by_id, insight_observation_ids,
                                                  observation_by_id, calculations)
                selected_observations = [observation_by_id[oid] for oid in referenced_observation_ids if oid in observation_by_id]
                from .presentation_numeric_evidence import check_selection_confidence, check_selection_page_references
                reason, confidence_errors = check_selection_confidence(
                    slide.selection_reason, selected_observations, result.document)
                errors.extend(f"slide {slide.id} {error}" for error in confidence_errors)
                reason, citation_errors = check_selection_page_references(
                    reason, referenced_pages.intersection(slide.source_pages, valid_pages))
                errors.extend(f"slide {slide.id} {error}" for error in citation_errors)
                from .flow_date_notation import normalize_bound_flow_dates
                def display_copy(text):
                    if text == slide.message and slide.id in horizon_messages:
                        return horizon_messages[slide.id]
                    return copies.get(text, text)
                if reason == slide.message and slide.id in horizon_messages:
                    reason = horizon_messages[slide.id]
                from adaptive_document_agent.agent.exhibit_subject import title_view
                proved = authored_context.get(slide.id)
                bound = proved.judgment if proved else None
                duration = proved.duration_title if proved else None
                fields = (title_view(slide.title, bound, duration_title=duration), display_copy(slide.message),
                          title_view(slide.analytical_question, bound, duration_title=duration),
                          reason, *(display_copy(b) for index,b in enumerate(slide.bullets)
                                    if index not in reported_positions.get(slide.id,set())), *block_titles)
                from adaptive_document_agent.services.source_day_count import mask_day_count_conventions
                conventions = set().union(*(qualitative_day_counts.get(iid, set()) for iid in insight_ids))
                fields = tuple(mask_day_count_conventions(field, conventions) for field in fields)
                from .presentation_numeric_evidence import mask_reported_currency_rates
                typed_fields=[]
                for field in fields:
                    field,rate_errors=mask_reported_currency_rates(field,selected_observations)
                    errors.extend(f'slide {slide.id} {error}' for error in rate_errors)
                    typed_fields.append(field)
                fields=tuple(typed_fields)
                from .presentation_numeric_evidence import mask_declared_calculated_amounts
                bound_calculations=[calculations[cid] for cid in slide.calculation_ids if cid in calculations]
                fields=tuple(mask_declared_calculated_amounts(field,selected_observations,bound_calculations)
                             for field in fields)
                from .calculated_count_change import mask_checked_count_changes
                fields=tuple(mask_checked_count_changes(field,selected_observations,bound_calculations)
                             for field in fields)
                claimed_numbers = set().union(*(self._numbers(normalize_bound_flow_dates(
                    without_source_label_annotations(field, selected_observations), selected_observations, result))
                    for field in fields))
                unsupported_numbers = claimed_numbers - allowed_numbers
                if unsupported_numbers:
                    errors.append(f"slide {slide.id} contains unsupported numeric claims: {sorted(unsupported_numbers)}")
                from .scoped_narrative_values import scoped_value_errors
                errors.extend(scoped_value_errors(slide, selected_observations, result.observations,
                                                  result=result, plan=plan, checked_context=authored_context))
                from .claim_validator import ClaimValidator
                from .presentation_direction_evidence import validate_displayed_claims
                errors.extend(issue.message for issue in validate_displayed_claims(
                    ClaimValidator(), slide, selected_observations, plan, chart_by_id, result=result,
                    checked_context=authored_context)
                              if issue.code == "non_monotonic_claim" or slide.calculation_ids)

        summaries = [slide for slide in plan.slides if slide.slide_type == "executive_summary"]
        risks = [slide for slide in plan.slides if slide.slide_type == "risks"]
        if summaries and risks:
            summary_text = {
                self._normalized_text(value)
                for value in (summaries[0].message, *summaries[0].bullets)
                if value.strip()
            }
            risk_text = {
                self._normalized_text(value)
                for value in (risks[0].message, *risks[0].bullets)
                if value.strip()
            }
            if summary_text & risk_text:
                errors.append("the risks slide repeats executive-summary language")

        if errors:
            raise ValueError("Invalid presentation plan: " + "; ".join(errors))
        return plan

    @staticmethod
    def _numbers(value: str) -> set[str]:
        from adaptive_document_agent.services.calendar_claims import split_calendar_dates
        value, calendar_dates = split_calendar_dates(value)
        value = PresentationPlanValidator._without_period_durations(value)
        value = PresentationPlanValidator._canonicalize_money_signs(value)
        # A range separator is not the sign of its second endpoint. Keep real
        # signed values (including a negative second endpoint) intact.
        value = re.sub(r"(?<=\d)[ \t]*[-–][ \t]*(?=\d)|(?<=%)[ \t]*[-–][ \t]*(?=\d)", " ", value)
        # Separate explicit currency/fiscal prefixes before tokenising. Otherwise
        # RMB286.7m used to be read as just '7' after the decimal point.
        currency = r"(?:RMB|CNY|CNH|USD|HKD|SGD|GBP|EUR|JPY|AUD|CAD|CHF)"
        value = re.sub(rf"(?i)\b{currency}\s*['\u2019]000(?:s)?\b", " ", value)
        value = re.sub(rf"(?i)\b({currency}|FY)(?=[+-]?\d)", r"\1 ", value)
        # An interim label such as 6M2023 is one period marker. Its leading
        # duration is not a standalone numerical claim, while the year must
        # remain available for provenance checks.
        # ``6M``/``9M`` are period-duration markers, whether or not the year is
        # attached (``6M2024``) or supplied elsewhere (``6M period``).  They do
        # not assert the standalone numbers 6/9.
        # Magnitude suffixes remain numeric claims.  The quantity validator
        # separately checks their meaning; the numeric-token gate compares the
        # complete decimal value rather than dropping a compact USD99M claim.
        value = re.sub(r"(?i)(?<=\d)(?:trillion|billion|million|thousand|bn|mn|[mkb])\b", " ", value)
        grouped_or_decimal = re.compile(
            r"(?<![A-Za-z0-9_.,])[+-]?(?:"
            r"\d{1,3}(?:[, '\u00a0\u202f\u2019]\d{3})+(?:\.\d+)?"
            r"|\d+(?:[.,]\d+)?"
            # A PDF year row followed by a percentage-header row is two fields.
            # Only horizontal spacing can attach a percent unit to a number.
            r")(?:[^\S\r\n]*%)?"
        )
        return calendar_dates | {
            PresentationPlanValidator._normalize_number(match)
            for match in grouped_or_decimal.findall(value)
        }

    @staticmethod
    def _without_period_durations(value: str) -> str:
        """Remove duration tokens only when they are not compact money.

        Currency context is inspected before currency prefixes are separated,
        so ``$6M``, ``USD 6M`` and ``USD6M`` remain monetary quantities. A bare
        ``6M`` is deliberately left ambiguous and validated as a quantity;
        ``6M2025`` or ``6M period`` supplies explicit period context.
        """
        # Half-year labels are periods too. Preserve the year for provenance;
        # never treat the leading 1/2 in 1H2024 or H12024 as a measured value.
        value = re.sub(r"(?i)(?<![A-Za-z0-9_.])(?:[12]H|H[12])\s*((?:19|20)\d{2})\b", r" \1", value)
        pattern = re.compile(
            r"(?i)(?<![A-Za-z0-9_.])(?:1[0-2]|[1-9])M"
            r"(?:(?P<year>\d{4})\b|(?=\s+(?:period|ended|ending)\b))"
        )
        if not pattern.search(value):
            return value
        money_spans = PresentationPlanValidator._money_spans(value)

        def replace(match):
            if any(start <= match.start() and match.end() <= end for start, end in money_spans):
                return match.group(0)
            return " " + (match["year"] or " ")

        return pattern.sub(replace, value)

    @staticmethod
    def _money_spans(value: str) -> list[tuple[int, int]]:
        """Locate compact magnitude amounts before period normalization."""
        currency = r"(?:US\$|HK\$|RMB|CNY|CNH|USD|HKD|SGD|GBP|EUR|JPY|AUD|CAD|CHF|[$€£¥￥])"
        number = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
        magnitude = r"(?:trillion|billion|million|thousand|bn|mn|[mkb])"
        # PDF text can contain thousands of consecutive layout spaces. Never
        # partition that whitespace between overlapping optional groups, or
        # start a suffix-currency search at every position in the same run.
        # Possessive whitespace is safe: the following tokens are non-space.
        decoration = r"\s*+(?:\(\s*+)?(?:[+\-\u2212]\s*+)?"
        closing = r"\s*+\)?"
        patterns = (
            re.compile(rf"(?i){currency}{decoration}{number}\s*+{magnitude}\b{closing}"),
            re.compile(rf"(?i)(?<![A-Za-z0-9_.])(?=[+\-\u2212(\d])"
                       rf"{decoration}{number}\s*+{magnitude}\b{closing}\s*+{currency}"),
        )
        return sorted({match.span() for pattern in patterns for match in pattern.finditer(value)})

    @staticmethod
    def _canonicalize_money_signs(value: str) -> str:
        """Normalize signed/accounting amount notation before tokenization."""
        value = value.replace("\u2212", "-")
        currency = r"(?:US\$|HK\$|RMB|CNY|CNH|USD|HKD|SGD|GBP|EUR|JPY|AUD|CAD|CHF|人民币|美元|港元|欧元|[$€£¥￥])"
        magnitude = r"(?:trillion\b|billion\b|million\b|thousand\b|bn\b|mn\b|[mkb]\b|万亿|十亿|百万|亿|万|千)(?:元)?"
        amount = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*" + magnitude
        value = re.sub(rf"(?i)(?<![\w-])negative\s+({currency})\s*({amount})", r"\1 -\2", value)
        value = re.sub(rf"(?i)(?<![A-Za-z0-9_])([+-])\s*({currency})\s*(?=\d)", r"\2 \1", value)
        value = re.sub(rf"(?i)({currency})\s*\(\s*({amount})\s*\)", r"\1 -\2", value)
        coefficient = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
        value = re.sub(rf"(?i)({currency})\s*\(\s*({coefficient})\s*\)\s*({magnitude})", r"\1 -\2 \3", value)
        value = re.sub(rf"(?i)\(\s*({amount})\s*\)\s*({currency})", r"-\1 \2", value)
        return re.sub(r"(?<![A-Za-z0-9_])([+-])\s+(?=\d)", r"\1", value)

    @staticmethod
    @lru_cache(maxsize=16384)
    def _normalize_number(value: str) -> str:
        clean = value.replace("\u00a0", " ").replace("\u202f", " ").replace("\u2019", "'").lstrip("+")
        suffix = "%" if clean.endswith("%") else ""
        clean = clean.removesuffix("%").rstrip()
        if re.fullmatch(r"-?\d{1,3}(?:[, ' ]\d{3})+(?:\.\d+)?", clean):
            clean = re.sub(r"[, ' ]", "", clean)
        elif clean.count(",") == 1 and "." not in clean:
            clean = clean.replace(",", ".")
        # Retained floats and prose integers denote the same exact value:
        # 65900.0 must support 65,900, without rounding a different value.
        if "." in clean:
            clean = clean.rstrip("0").rstrip(".")
        return clean + suffix

    @staticmethod
    def _normalized_text(value: str) -> str:
        # Keep letters and digits in the actual display language. Reducing
        # different CJK sentences to an empty string creates false duplicates.
        return " ".join(re.sub(r"(?:[^\w%]|_)+", " ", value.casefold()).split())

    @classmethod
    def _allowed_company_numbers(
        cls,
        pages: set[int],
        result: PipelineResult,
    ) -> set[str]:
        text_parts: list[str] = []
        page_by_num = {page.page_number: page.text for page in result.document.pages}
        for p in pages:
            if p in page_by_num:
                text_parts.append(page_by_num[p])
        for obs in result.observations:
            obs_pages = {source.page for source in obs.evidence}
            if obs_pages & pages:
                for val in (obs.value, obs.raw_value, obs.period, obs.entity):
                    if val is not None:
                        text_parts.append(str(val))
                if obs.dimensions:
                    text_parts.extend(str(v) for v in obs.dimensions.values())
        for insight in result.insights:
            insight_pages = {source.page for source in insight.evidence}
            if insight_pages & pages:
                text_parts.append(insight.title)
                text_parts.append(insight.narrative)
        return set().union(*(cls._numbers(part) for part in text_parts))
