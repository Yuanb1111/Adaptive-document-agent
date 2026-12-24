"""Final unit, data density and chart-to-narrative checks before PPT export."""

import re

from adaptive_document_agent.document_model.metric_semantic_classifier import is_financial_statement_metric
from adaptive_document_agent.document_model.topic_matcher import is_positive_topic_mismatch
from adaptive_document_agent.extraction.column_roles import explicit_percentage, intrinsic_percentage
from adaptive_document_agent.models import PipelineResult
from .archived_table_notes import archived_annotation_rows


def validate_presentation_data(result: PipelineResult):
    from adaptive_document_agent.services.qa_reporter import QAItem

    issues = []
    if result.executive_brief:
        from adaptive_document_agent.services.executive_brief import validate_executive_brief
        issues.extend(QAItem(code="invalid_executive_brief", severity="CRITICAL", message=error)
                      for error in validate_executive_brief(result.executive_brief, result))
    scoped_ids = _presentation_evidence_ids(result)
    selected_tables = {
        table_id
        for obs in result.observations if scoped_ids is not None and obs.id in scoped_ids
        for table_id in (obs.effective_table_id, *(e.table_id for e in obs.evidence))
        if table_id
    }
    for page in result.document.pages:
        for table_index, table in enumerate(page.tables):
            notes = (archived_annotation_rows(table, page, result.observations)
                     if any(row.alignment_status == "ambiguous" for row in table.rows) else set())
            for row_index, row in enumerate(table.rows):
                if row.alignment_status == "ambiguous":
                    if row_index in notes:
                        issues.append(QAItem(code="archived_table_footnote", severity="WARNING",
                            related_ids=[table.table_id], message=f"Page {row.page}, row {row_index + 1} "
                            "retains a numbered source footnote in the archived grid."))
                        continue
                    following = page.tables[table_index + 1] if table_index + 1 < len(page.tables) else None
                    if (row_index == len(table.rows) - 1 and
                            _archived_next_period_header(table, following, row, page, result.observations)):
                        issues.append(QAItem(code="archived_period_header", severity="WARNING", related_ids=[table.table_id],
                            message=f"Page {row.page}: the archived raw grid includes the next table's date header. "
                                    "Both header tiers are retained as source evidence."))
                        continue
                    severity = "CRITICAL" if scoped_ids is None or table.table_id in selected_tables else "WARNING"
                    issues.append(QAItem(code="ambiguous_table_alignment", severity=severity, related_ids=[table.table_id],
                        message=f"Table {table.table_id}, page {row.page}, row {row_index + 1} has unresolved blank-cell alignment. Raw values are retained; re-extract with source geometry before export."))
    for obs in result.observations:
        is_pct = obs.unit in {"%", "percent", "percentage"} or obs.unit_family == "percentage"
        source_labels = [e.row_label for e in obs.evidence if e.row_label]
        source_label = source_labels[0] if source_labels else re.sub(r"\s*%\s*$", "", obs.metric_original)
        monetary = is_financial_statement_metric(source_label) and not intrinsic_percentage(source_label)
        strong_pct = explicit_percentage(obs.raw_value) or intrinsic_percentage(source_label) or any(
            explicit_percentage(e.column_label) for e in obs.evidence
        )
        if monetary and ((is_pct and not strong_pct) or (not is_pct and "%" in obs.display_value)):
            issues.append(QAItem(
                code="monetary_percentage_mismatch", severity="CRITICAL" if scoped_ids is None or obs.id in scoped_ids else "WARNING", related_ids=[obs.id],
                message=f"Metric '{obs.metric_original}' is displayed as a percentage without source percentage evidence. Re-evaluate column {obs.column_id} in table {obs.effective_table_id}.",
            ))
        if is_pct and obs.value is not None and abs(obs.value) > 1000:
            issues.append(QAItem(
                code="implausible_percentage", severity="CRITICAL" if scoped_ids is None or obs.id in scoped_ids else "WARNING", related_ids=[obs.id],
                message=f"Metric '{obs.metric_original}' has implausible percentage {obs.value:g}%. Re-evaluate the source column role and alignment before export.",
            ))

    # This gate also covers legacy/fallback exports without an LLM slide plan.
    from adaptive_document_agent.document_model.series import metric_key, metric_identity_key, source_context_key
    from adaptive_document_agent.services.composition_data import uses_composition_data, composition_data
    observation_map = {o.id: o for o in result.observations}
    planned_chart_ids = _planned_chart_ids(result)
    for chart in result.charts:
        if planned_chart_ids is not None and chart.id not in planned_chart_ids:
            continue
        values = [observation_map[oid] for oid in chart.observation_ids if oid in observation_map]
        if uses_composition_data(chart):
            try:
                composition_data(chart, values, [observation_map[oid] for oid in chart.total_observation_ids if oid in observation_map])
            except ValueError as exc:
                issues.append(QAItem(code="invalid_composition_chart", severity="CRITICAL", related_ids=[chart.id], message=str(exc)))
        elif chart.chart_type in {"line", "area", "bar"}:
            identities = {}
            contexts = {}
            for value in values:
                identities.setdefault(metric_key(value), set()).add(metric_identity_key(value))
                contexts.setdefault(metric_key(value), set()).add(source_context_key(value))
            mixed_identity = not (chart.series_dimension or chart.x_dimension) and any(len(keys) > 1 for keys in identities.values())
            if mixed_identity or any(len(keys) > 1 for keys in contexts.values()):
                issues.append(QAItem(code="mixed_metric_context", severity="CRITICAL", related_ids=[chart.id],
                    message=f"Chart '{chart.title}' mixes same-label measures with different source contexts or categories."))

    if not result.presentation_plan:
        return issues
    if result.presentation_plan.themes or any(s.theme_id or s.calculation_ids for s in result.presentation_plan.slides):
        from .narrative_plan_validator import validate_narrative_plan
        for error in validate_narrative_plan(result.presentation_plan, result):
            issues.append(QAItem(code="narrative_evidence_contract", severity="CRITICAL", message=error))
    observations = {o.id: o for o in result.observations}
    from .presentation_topic_relations import TopicRelationValidator
    topic_relations = TopicRelationValidator(result)
    charts = {c.id: c for c in result.charts}
    authored_context = None
    seen = {}
    for slide in result.presentation_plan.slides:
        if slide.slide_type not in {"analysis", "executive_summary"}:
            continue
        chart_ids = set(slide.chart_ids) | {cid for b in slide.visual_blocks for cid in b.chart_ids}
        obs_ids = set(slide.observation_ids) | {oid for b in slide.visual_blocks for oid in b.observation_ids}
        for cid in chart_ids:
            chart = charts.get(cid)
            if chart:
                from adaptive_document_agent.services.composition_data import uses_composition_data, composition_data
                requested_types = {chart.chart_type, *(b.chart_type for b in slide.visual_blocks if cid in b.chart_ids and b.chart_type)}
                for requested_type in requested_types:
                    if not uses_composition_data(chart.model_copy(update={"chart_type": requested_type})):
                        continue
                    try:
                        composition_data(chart.model_copy(update={"chart_type": requested_type}),
                            [observations[oid] for oid in chart.observation_ids if oid in observations],
                            [observations[oid] for oid in chart.total_observation_ids if oid in observations])
                    except ValueError as exc:
                        issues.append(QAItem(code="invalid_composition_chart", severity="CRITICAL", slide_id=slide.id,
                            related_ids=[cid], message=str(exc)))
                obs_ids.update(chart.observation_ids)
                # Use positive mismatch evidence so an unfamiliar title is not
                # treated as proof that the source metric is wrong.
                titles = {chart.title, *(b.title for b in slide.visual_blocks if b.chart_ids == [cid] and b.title)}
                for title in titles:
                    chart_topic = slide.model_copy(update={"title": title, "message": "", "section_title": "", "bullets": []})
                    if any(is_positive_topic_mismatch(observations[oid], chart_topic)
                           for oid in chart.observation_ids if oid in observations):
                        issues.append(QAItem(code="chart_title_data_mismatch", severity="CRITICAL",
                            slide_id=slide.id, related_ids=[cid], message=f"Chart '{title}' does not match its linked metric data."))
            if cid not in slide.chart_ids:
                if not chart or any(oid not in observations for oid in chart.observation_ids):
                    issues.append(QAItem(code="chart_mismatch", severity="CRITICAL", slide_id=slide.id,
                        related_ids=[cid], message=f"Visual block on slide {slide.id} references missing chart data."))
                elif any(topic_relations.mismatch(observations[oid], slide) for oid in chart.observation_ids):
                    issues.append(QAItem(code="chart_topic_mismatch", severity="CRITICAL", slide_id=slide.id,
                        related_ids=[cid], message=f"Visual block chart {cid} does not match slide '{slide.title}'."))
        block_ids = {oid for b in slide.visual_blocks for oid in b.observation_ids} - set(slide.observation_ids)
        kpi_ids = {oid for b in slide.visual_blocks if b.role == "kpi" for oid in b.observation_ids}
        if any(topic_relations.mismatch(observations[oid], slide, is_supporting_kpi=oid in kpi_ids) for oid in block_ids if oid in observations):
            issues.append(QAItem(code="slide_topic_mismatch", severity="CRITICAL", slide_id=slide.id,
                related_ids=sorted(block_ids), message=f"Visual block table does not match slide '{slide.title}'."))
        from .scoped_narrative_values import scoped_value_errors
        if (authored_context is None and slide.slide_type == "analysis"
                and any('The source states, “' in text for text in slide.bullets)):
            from adaptive_document_agent.agent.retained_page_sources import bound_authored_context
            authored_context = bound_authored_context(result, result.presentation_plan)
        for error in scoped_value_errors(slide, [observations[oid] for oid in obs_ids if oid in observations],
                                         result.observations, result=result, plan=result.presentation_plan,
                                         checked_context=authored_context):
            issues.append(QAItem(code="metric_value_provenance_mismatch", severity="CRITICAL", slide_id=slide.id, message=error))
        if slide.slide_type != "analysis":
            continue
        numeric_ids = {oid for oid in obs_ids if oid in observations and observations[oid].value is not None}
        if len(numeric_ids) < 2:
            issues.append(QAItem(code="insufficient_analysis_content", severity="WARNING" if numeric_ids else "CRITICAL", slide_id=slide.id,
                message=f"Slide '{slide.title}' has fewer than two retained numeric observations for analysis."))
        signature = (frozenset(obs_ids), slide.slide_role, " ".join(slide.title.casefold().split()),
                     " ".join(slide.message.casefold().split()))
        if obs_ids and signature in seen:
            issues.append(QAItem(code="redundant_analysis_slide", severity="WARNING", slide_id=slide.id,
                message=f"Slide {slide.id} repeats the title, narrative and evidence of slide {seen[signature]}."))
        seen[signature] = slide.id
    return issues


def _archived_next_period_header(table, following, row, page, observations):
    """Recognize an exact two-tier header shared across an archived table boundary."""
    from adaptive_document_agent.extraction.borderless_table_extractor import BorderlessTableExtractor
    if (following is None or following.page != row.page or page.page_number != row.page
            or not table.bbox or not following.bbox or table.bbox[3] > following.bbox[1]
            or len(table.raw_cells) < 2 or table.raw_cells[-2] != row.cells
            or len(table.raw_body_lines) < 2 or len(row.cells) < 2 or not row.cells[0]):
        return False
    caption, years = table.raw_body_lines[-2:]
    if not BorderlessTableExtractor._date_header(caption):
        return False
    cells = [str(cell).strip() for cell in row.cells if cell]
    tier = table.raw_cells[-1]
    tokens = years.split()
    if (len(cells) != 2 or ' '.join(cells).rstrip(',') != caption.rstrip(',')
            or len(tokens) < 2 or any(not re.fullmatch(r'(?:19|20)\d{2}', token) for token in tokens)
            or not tier or tier[0] or list(tier[1:]) != tokens
            or not any(a == caption and b == years for a, b in zip(following.raw_header_lines, following.raw_header_lines[1:]))
            or ' '.join([caption, *tokens]) not in ' '.join(page.text.split())):
        return False
    # A ledger that actually consumed this purported data row must be repaired.
    return not any((ob.effective_table_id == table.table_id and ob.metric_original.strip() == cells[0])
                   or any(ev.table_id == table.table_id and (ev.row_label or '').strip() == cells[0]
                          for ev in ob.evidence) for ob in observations)


def _presentation_evidence_ids(result: PipelineResult) -> set[str] | None:
    """Keep questionable unused facts visible without blocking a sourced deck."""
    if not result.presentation_plan and not result.presentation_topics:
        # Legacy plans have no bounded audience evidence contract.
        return None
    planned_chart_ids = _planned_chart_ids(result)
    ids = {
        oid for chart in result.charts
        if planned_chart_ids is None or chart.id in planned_chart_ids
        for oid in (*chart.observation_ids, *chart.total_observation_ids)
    }
    if result.presentation_plan:
        ids.update(oid for theme in result.presentation_plan.themes for oid in theme.observation_ids)
        for slide in result.presentation_plan.slides:
            ids.update(slide.observation_ids)
            ids.update(oid for block in slide.visual_blocks for oid in block.observation_ids)
    if result.presentation_topics and not result.presentation_plan:
        from adaptive_document_agent.agent.presentation_topic_selector import series_directory
        _, lookup = series_directory(result)
        ids.update(
            obs.id for topic in result.presentation_topics.topics
            for series_id in topic.series_ids for obs in lookup.get(series_id, [])
        )
    return ids


def _planned_chart_ids(result: PipelineResult) -> set[str] | None:
    if not result.presentation_plan:
        return None
    return {
        chart_id
        for slide in result.presentation_plan.slides
        for chart_id in (*slide.chart_ids, *(cid for block in slide.visual_blocks for cid in block.chart_ids))
    }
