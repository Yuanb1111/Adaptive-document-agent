"""Compile each summary measurement against one original, owned occurrence."""
from collections import defaultdict
from types import SimpleNamespace

from adaptive_document_agent.models.executive_brief import BriefQuote
from adaptive_document_agent.models.summary import SummaryValue, SummaryValueEvidence, SummaryValueLink
from .brief_table_evidence import quoted_table_context
from .relation_spans import keys, occurrences as phrase_spans
from .source_quotes import normalize_quote, split_literal_quote
from .summary_ranges import line_bounds, locate_range
from .summary_witness import calendar_coordinates, candidate_points, prose_witness, supports_legacy_reference
from .summary_value_spans import common_subject, identity, local_prefix, names, occurrences, period_keys


def _compatible(claim, periods):
    if not claim.periods:
        return not (claim.forecast and periods)
    if len(claim.periods) != len(periods):
        return False
    return all(c == p or ('FY' + c == p) or (c == 'FY' + p)
               for c, p in zip(claim.periods, periods))


def _subjects(text, claim, passage, local, link, *, row=False):
    prefix = text[claim.sentence_start:claim.start]
    own = local_prefix(claim.before)
    local = local_prefix(local)
    if not names(own):
        own = prefix
    if not names(local):
        local = passage
    if link:
        preceding = any(phrase_spans(own, keys(link.subject)))
        following = any(not claim.after[:hit.start].strip() for hit in phrase_spans(claim.after, keys(link.subject)))
        if (not (preceding or following)
                or not any(phrase_spans(local, keys(link.source_subject)))
                or not identity(link.source_subject)
                or not set(identity(link.source_subject)) <= set(identity(link.subject))
                or (row and normalize_quote(link.source_subject) != normalize_quote(passage))
                or (not row and not set(identity(link.subject)) <= set(identity(passage)))):
            return None
        return link.subject, link.source_subject
    # A unit followed immediately by its noun may be inverted in the source.
    # A subject inside another value's clause cannot match by sentence union.
    following = names(claim.after)
    preceding = names(local)
    if (following and preceding and following[0][0] == preceding[-1][0]
            and not claim.after[:following[0][1].start].strip()):
        return common_subject(claim.after, local)
    a, b = common_subject(own, local)
    if a:
        return a, b
    return None


def _validate_link(text, claim, link):
    historical = (isinstance(link, SummaryValueLink) and link.role == 'unspecified'
                  and claim.forecast_inherited)
    if (link.value_text != claim.raw or link.period_text not in text[claim.sentence_start:claim.sentence_end]
            or period_keys(link.period_text) != claim.periods
            or calendar_coordinates(link.period_text) != calendar_coordinates(claim.period_text)
            or claim.forecast_conflict or (claim.forecast != (link.role == 'forecast') and not historical)):
        raise ValueError(f'Value declaration does not match its wording or period: {claim.raw}')


def _record(claim, link, subjects, periods, raw_period, raw_value, line, passage, start, **grid):
    currency, number, unit = claim.quantity
    return SummaryValue(start=claim.start, end=claim.end, value_text=claim.raw,
        subject=subjects[0], period_text=link.period_text if link else claim.period_text,
        role='forecast' if claim.forecast else (link.role if link else 'unspecified'),
        currency=currency, coefficient=number, unit=unit, basis=claim.basis,
        periods=periods, source_subject=subjects[1], source_period=raw_period,
        source_line=line, source_quote=passage, source_value=raw_value,
        source_start=start, source_end=start+len(raw_value), **grid)


def _prose(text, claim, link, source, candidates, first, scope):
    for point in candidates:
        if (claim.quantity != point.quantity or claim.basis != point.basis
                or not _compatible(claim, point.periods) or claim.forecast != point.forecast
                or calendar_coordinates(claim.period_text) != calendar_coordinates(point.period_text)
                or point.forecast_conflict or (scope and point.periods and not claim.periods)):
            continue
        line = first + source.count('\n', 0, point.start)
        passage = source[point.sentence_start:point.sentence_end].strip()
        subjects = _subjects(text, claim, passage, point.before, link)
        if not subjects or (not link and claim.sentence_start + len(claim.before) == claim.start
                and subjects[0] in claim.before and not set(identity(claim.before)) <= set(identity(passage))):
            continue
        witness = prose_witness(source, point, subjects[1], scope, subjects[0])
        if link and not witness:
            continue
        if isinstance(link, SummaryValueLink) and not supports_legacy_reference(
                link, witness, source, first, line, point):
            continue
        yield _record(claim, link, subjects, point.periods, point.period_text, point.raw,
                      line, passage, point.start, witness=witness)


def _grid_cells(result, source, page, quote, first, offset):
    evidence = [BriefQuote(page=page, text=q) for q in split_literal_quote(quote)]
    context = quoted_table_context(SimpleNamespace(evidence=evidence), result,
                                   excerpts={page: quote}, retain_cells=True)
    lines = quote.splitlines(keepends=True)
    located = {}
    for cell in context.cells:
        key = cell.table_id, cell.row
        if key not in located:
            needle = normalize_quote(' '.join(cell.row_cells))
            matches = [(i, line) for i, line in enumerate(lines) if needle == normalize_quote(line)]
            if len(matches) != 1:
                located[key] = None
            else:
                index, raw = matches[0]
                positions, end = [], 0
                for value in cell.row_cells:
                    pos = raw.find(value, end)
                    if pos < 0:
                        positions = []
                        break
                    positions.append(pos)
                    end = pos + len(value)
                base = offset + sum(map(len, lines[:index]))
                headers = tuple(line.strip() for line in lines[:index] if line.strip()
                                and normalize_quote(line) in cell.headers)
                located[key] = (raw.strip(), positions, base, headers)
        if not located[key]:
            continue
        raw, positions, base, headers = located[key]
        if not positions or (cell.period and not any(cell.period[-4:] in h for h in headers)):
            continue
        pos = base + positions[cell.column]
        yield cell, raw, first + source.count('\n', 0, pos), pos, headers


def _table(text, claim, link, cells, scope):
    for cell, raw, line, start, headers in cells:
        periods = (cell.period,) if cell.period else ()
        if (cell.quantity != claim.quantity or not _compatible(claim, periods)
                or claim.forecast or (isinstance(link, SummaryValueLink) and link.source_line != line)
                or (scope and cell.period and not claim.periods)
                or cell.basis.removeprefix('per ').lstrip('/') != claim.basis):
            continue
        subjects = _subjects(text, claim, cell.label, cell.label, link, row=True)
        if not subjects:
            continue
        yield _record(claim, link, (subjects[0], cell.label), periods, cell.period[-4:], cell.raw,
                      line, raw, start, table_id=cell.table_id, row=cell.row,
                      column=cell.column, headers=headers)


def _ordered_columns(pairs):
    positions = defaultdict(list)
    for claim, value in pairs:
        if value.table_id and not claim.periods:
            positions[value.table_id, value.row, value.unit].append(value.column)
    return all(ids == sorted(set(ids)) for ids in positions.values())


def compile_values(fact, result, source, *, block_id, page, first, start, end, links=(), evidence=None):
    """A complete new proof or a validation error. Never silently drop a declaration."""
    from .executive_brief import _quantities
    bare = {v for link in links for c, v, u in _quantities(link.value_text) if not c and not u}
    # Dropping both currency and scale must not remove a measured operand
    # from the check. Keep untyped identifiers and dates out of that contract.
    untyped = {v for c, v, u in _quantities(fact.text) if not c and not u}
    stripped = untyped & {v for c, v, u in _quantities(source) if c or u} if untyped else set()
    claims = list(occurrences(fact.text, bare | stripped))
    scoped = evidence is not None
    if any(isinstance(link, SummaryValueLink) == scoped for link in links):
        raise ValueError('The source contract does not match the value declarations')
    if (scoped or links) and len(links) != len(claims):
        raise ValueError('Every measured value needs its own declaration in text order')
    if not claims:
        if fact.value_evidence is not None:
            raise ValueError('A measured fact lost its original value wording')
        return fact
    lines = source.splitlines(keepends=True)
    if not first <= start <= end < first + len(lines):
        raise ValueError('Value evidence is outside its assigned part')
    scope = locate_range(source, evidence) if scoped else None
    if scope:
        if line_bounds(source, first, scope) != (start, end):
            raise ValueError('Summary range and verified quote coordinates disagree')
        quote, left = scope.text, scope.start
    else:
        supplied = ''.join(lines[start-first:end-first+1])
        quote = supplied.strip()
        left = sum(map(len, lines[:start-first])) + len(supplied) - len(supplied.lstrip())
    right = left + len(quote)
    source_points = list(candidate_points(source, bare, scope))
    # Physical table cells have typed columns. Never reinterpret one as a
    # free-standing prose number, or hide a second match in the same range.
    cells = list(_grid_cells(result, source, page, quote, first, left)) if scoped else None
    if cells:
        positions = {start for _, _, _, start, _ in cells}
        source_points = [point for point in source_points if point.start not in positions]
    selected = []
    for i, claim in enumerate(claims):
        link = links[i] if links else None
        if claim.forecast_conflict:
            raise ValueError('Contradictory forecast qualification')
        if link:
            _validate_link(fact.text, claim, link)
        options = list(_prose(fact.text, claim, link, source, source_points, first, scope))
        if scoped or not options:
            if cells is None:
                cells = list(_grid_cells(result, source, page, quote, first, left))
            options.extend(_table(fact.text, claim, link, cells, scope))
        local = [v for v in options if left <= v.source_start and v.source_end <= right]
        if local:
            options = local
        elif not link:
            # A legacy narrow span can be completed only for a compound fact
            # with an explicit period and an independently matched subject.
            options = [v for v in options if len(claims) > 1 and claim.periods and names(v.subject)
                       and set(identity(local_prefix(claim.before))) <= set(identity(v.source_quote))]
        if len(options) != 1:
            raise ValueError(f'{fact.label}: {claim.raw} {claim.periods} needs one original subject, '
                             f'unit and period match, found {len(options)}')
        value, = options
        if any(v.source_start == value.source_start for v in selected):
            raise ValueError('A single source observation cannot supply two measurements')
        selected.append(value)
    if not any(left <= v.source_start and v.source_end <= right for v in selected):
        raise ValueError('The declared quote anchors none of its values')
    if not _ordered_columns(zip(claims, selected, strict=True)):
        raise ValueError('Implicit periods must follow the original column order')
    # Legacy consumers require one contiguous quotation. Its intervening
    # numbers never become value bindings. Preserve the declared span as well.
    low, high = left, right
    for v in selected:
        pos = source.rfind(v.source_quote, 0, v.source_start + len(v.source_quote))
        if pos < 0 or not pos <= v.source_start < pos + len(v.source_quote):
            raise ValueError('Value does not belong to its original passage')
        low, high = min(low, pos), max(high, pos + len(v.source_quote))
    if scope and (low, high) != (scope.start, scope.end):
        raise ValueError('A measurement cannot extend its declared evidence range')
    proof = SummaryValueEvidence(block_id=block_id, page=page, part_start=first,
        quote_start_line=start, quote_end_line=end, declared_quote=quote,
        links=tuple(links), values=tuple(selected), evidence=evidence, scope=scope)
    return type(fact)(**fact.model_dump(exclude={'source_quote', 'value_evidence'}),
                      source_quote=source[low:high], value_evidence=proof)


def evidence_quotes(fact):
    """Supply the brief checker with actual citations, never the intervening gap."""
    proof = fact.value_evidence
    if not proof:
        return [fact.source_quote]
    citations = [proof.declared_quote]
    for value in proof.values:
        if value.source_quote not in proof.declared_quote and value.source_quote not in citations:
            citations.append(value.source_quote)
    return citations


def value_errors(fact, result, source, page, part=None):
    proof = fact.value_evidence
    if proof is None:
        return []
    if proof.page != page or (part and (proof.block_id, proof.part_start) != (part.block_id, part.start_line)):
        return ['Summary value evidence changed source ownership']
    try:
        bound = compile_values(fact, result, source, block_id=proof.block_id, page=page,
            first=proof.part_start, start=proof.quote_start_line, end=proof.quote_end_line,
            links=proof.links, evidence=proof.evidence)
    except ValueError as exc:
        return [str(exc)]
    if (bound.source_quote, bound.value_evidence) != (fact.source_quote, proof):
        return ['Summary value changed its original subject, unit, period or evidence']
    return []


def publication_value_errors(item, owners, result):
    """Recheck edited copy, including continuations, against the cited occurrences.

    A deliberately cited literal passage remains eligible for fresh editorial
    claims. Intervening text in a selective fact's display quote does not.
    """
    values, literal, errors = [], [], []
    for part, fact in owners:
        if fact.value_evidence:
            errors.extend(value_errors(fact, result, part.source_text, part.source_page, part))
            values.extend(fact.value_evidence.values)
        elif fact.evidence_only:
            literal.append(fact.source_quote)
            for sibling in part.facts:
                if sibling.value_evidence:
                    errors.extend(value_errors(sibling, result, part.source_text, part.source_page, part))
                    values.extend(v for v in sibling.value_evidence.values
                                  if v.source_quote in fact.source_quote
                                  and all(h in fact.source_quote for h in v.headers))
    if errors or not values:
        return errors
    bare = {v.coefficient for v in values}
    cells = []
    for claim in occurrences(item.text, bare):
        if claim.forecast_conflict:
            errors.append(f'{item.label}: ambiguous or negated forecast')
            continue
        matching = [v for v in values if v.coefficient == claim.quantity[1]]
        if not matching and literal and any(claim.quantity == o.quantity
                and _compatible(claim, o.periods) and claim.forecast == o.forecast
                for quote in literal for o in occurrences(quote, bare)):
            continue
        matches = [v for v in matching
                   if (v.currency, v.coefficient, v.unit) == claim.quantity and v.basis == claim.basis
                   and (v.table_id or calendar_coordinates(claim.period_text) == calendar_coordinates(v.source_period))
                   and _compatible(claim, v.periods) and claim.forecast == (v.role == 'forecast')]
        if not matches:
            errors.append(f'{item.label}: {claim.raw} no longer matches a cited value and period')
            continue
        # When both subjects are visible, another subject's equal number is
        # insufficient. Preserve independent meaning review of paraphrases.
        own = local_prefix(claim.before)
        if not names(own):
            own = item.text[claim.sentence_start:claim.start]
        visible = [(span.end, v) for v in values for span in phrase_spans(own, keys(v.subject))]
        following = [v for v in values for span in phrase_spans(claim.after, keys(v.subject))
                     if not claim.after[:span.start].strip()]
        if visible or following:
            closest = following or [v for end, v in visible if end == max(pos for pos, _ in visible)]
            matches = [v for v in matches if v in closest]
            if not matches:
                errors.append(f'{item.label}: {claim.raw} belongs to another cited subject')
        locations = {(v.table_id, v.row, v.column): v for v in matches if v.table_id}
        if len(locations) == 1:
            cells.append((claim, next(iter(locations.values()))))
        elif len(locations) > 1:
            errors.append(f'{item.label}: {claim.raw} needs an unambiguous column or period')
    if not _ordered_columns(cells):
        errors.append(f'{item.label}: implicit periods changed the original column order')
    return errors
