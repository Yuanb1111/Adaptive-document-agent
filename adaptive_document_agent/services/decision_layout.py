"""Plan the native Fourier boxes using glyph widths, before independent review."""
from collections import Counter
from dataclasses import dataclass
from itertools import combinations

from adaptive_document_agent.models.decision import DecisionPage
from .decision_quantities import figure_tokens
from .text_capacity import wrap_copy


def line_count(text, width, pt):
    return len(wrap_copy(text, width, pt))


def paired_row_style(page):
    """Font, vertical inset and total padding shared by fit and serialization."""
    if page.layout in ('annual_and_balances','statement','paired_table'):
        extra = len(page.reconciliation.additional) if page.reconciliation else 0
        count = len(page.measures) + extra + (2 if page.layout=='annual_and_balances' else 1)
        available = 6.25-content_top(page)-max(.62,.295*line_count(page.implication,11.28,16)+.07)-.13
        # Include a comparison row if the reported rate needs a second reading.
        count += int(page.reconciliation is not None)
        for size, inset, padding in [(13,.02,.055),(12,.015,.04),(11,.012,.03)]:
            lines = count + sum(max(0,line_count(m.label,3.72,size)-1) for m in page.measures)
            if lines*size/60 + count*padding <= available:
                return size,inset,padding
        return 11,.012,.03
    return 13, .02, .055


def content_top(page):
    # Keep in sync with the 32/18pt native placeholders and logo clearance.
    title = max(.50, line_count(page.title, 8.91, 32) * 32 / 72 * 1.22 + .02)
    sub = max(.33, line_count(page.takeaway, 8.91, 18) * 18 / 72 * 1.22 + .02)
    return max(1.45, .27 + title + .08 + sub + .12) + .06


@dataclass(frozen=True)
class Columns:
    ordinal: int = 24
    heading_x: float = 1.38
    heading_pt: int = 18
    body_x: float = 4.58
    body_pt: int = 16

    @property
    def heading_width(self):
        return self.body_x - self.heading_x - .14

    @property
    def body_width(self):
        return 12.04 - self.body_x


STANDARD = Columns()


def point_heights(page, style=STANDARD):
    return [max(.60, style.heading_pt * .0178 * line_count(
                    p.heading, style.heading_width-.10, style.heading_pt) + .10,
                style.body_pt * .0172 * line_count(
                    p.text, style.body_width-.14, style.body_pt) + .10) for p in page.points]


def columns(page, available):
    """Try wider columns before reducing type. Never clip or shrink below 14 pt."""
    if sum(point_heights(page)) <= available:
        return STANDARD
    for pt in (16, 15, 14):
        for x in (4.15, 3.88, 3.60, 4.42):
            style = Columns(18, 1.14, pt, x, pt)
            if sum(point_heights(page, style)) <= available:
                return style
    return STANDARD


def point_offsets(page, available):
    heights = point_heights(page, columns(page, available))
    extra = available - sum(heights)
    if extra < -.01:
        raise ValueError(f'Decision points exceed their measured space on {page.title!r}.')
    gap = max(0., extra) / len(heights)
    cursor = gap * .24
    for height in heights:
        yield cursor, height
        cursor += height + gap


def _breaks(page, spare):
    """Pick the fewest pages, then the most even contiguous groups of complete points."""
    if (not spare or len(page.points) < 2 or line_count(page.title, 8.91, 32) > 2
            or line_count(page.takeaway, 8.91, 18) > 3):
        return ()
    available = 6.25 - content_top(page)
    heights = point_heights(page)
    if sum(heights) <= available or max(heights) > available:
        return ()
    # A narrative has at most four points, hence at most seven possible partitions.
    for extra in range(1, min(spare + 1, len(heights))):
        choices = []
        for cuts in combinations(range(1, len(heights)), extra):
            edges = (0, *cuts, len(heights))
            loads = [sum(heights[a:b]) for a, b in zip(edges, edges[1:])]
            if max(loads) <= available:
                choices.append((sum(h*h for h in loads), cuts))
        if choices:
            return min(choices)[1]
    return ()


def paginate_narratives(draft, page_limit):
    """Spend spare authored pages before copy fitting. Exhibit IDs never move."""
    spare = page_limit - len(draft.pages)
    if spare <= 0:
        return draft, {}
    choices = []
    for index, page in enumerate(draft.pages):
        if isinstance(page, DecisionPage) and (cuts := _breaks(page, spare)):
            choices.append((len(cuts), index, cuts))
    # If several pages compete, rescue as many complete pages as possible.
    selected = {}
    for cost, index, cuts in sorted(choices):
        if cost > spare:
            break
        selected[index] = cuts
        spare -= cost
    if not selected:
        return draft, {}

    pages, continuations = [], {}
    intro = draft.introduction_after
    for index, page in enumerate(draft.pages):
        if index not in selected:
            pages.append(page)
            continue
        cuts = selected[index]
        if index < draft.introduction_after:
            intro += len(cuts)
        start = 0
        for end in (*cuts, len(page.points)):
            if start:
                # JSON keys are one-based positions in the expanded authored sequence.
                continuations[str(len(pages)+1)] = start
            pages.append(page.model_copy(update={'points':page.points[start:end]}))
            start = end
    return draft.model_copy(update={'pages':pages, 'introduction_after':intro}), continuations


def chart_width(exhibit):
    return (11.60 - .32 * (panel_count(exhibit)-1)) / panel_count(exhibit)


def panel_count(exhibit):
    return 2 if exhibit.layout == 'chart_table' else max(1, len(exhibit.chart_measures))


def ensure_comparison(draft, rows):
    """Keep the selected measures and their order when a plan has only tables."""
    if any(len(e.chart_measures)>=2 for e in draft.exhibits):
        return
    for exhibit in draft.exhibits:
        if exhibit.layout!='table' or len(exhibit.measures) not in (2,3):
            continue
        series = [rows.get(m.series) for m in exhibit.measures]
        if (all(series) and len({(row.periods,row.unit) for row in series})==1
                and all(m.mark=='bar' for m in exhibit.measures)):
            exhibit.layout='charts'


def editorial_fields(draft, *, standard_only=False):
    """Yield only fields that cannot fit the native boxes after ordinary wrapping."""
    def measure(path, obj, name, width, size, limit):
        value = getattr(obj, name)
        if line_count(value, width, size) > limit:
            yield path + name, obj, name, dict(text=value, width_inches=width, font_pt=size,
                                                maximum_lines=limit)

    yield from measure('', draft, 'subject', 6.6, 26, 3)
    for i, page in enumerate(draft.pages):
        key = f'pages.{i}.'
        # Two table headers consume extra height. Reserve both before asking
        # for a copy fit so the native writer can keep its normal row font.
        paired = page.layout in ('annual_and_balances','paired_table')
        dense = paired and len(page.measures)>=11
        yield from measure(key, page, 'title', 8.91, 32, 1 if dense else 2)
        yield from measure(key, page, 'takeaway', 8.91, 18, 1 if dense else 3)
        height = 6.25 - content_top(page)
        if isinstance(page, DecisionPage):
            style = STANDARD if standard_only else columns(page, height)
            if sum(point_heights(page, style)) <= height:
                continue
            slot = max(.66, height / len(page.points)) - .10
            for j, point in enumerate(page.points):
                p = f'{key}points.{j}.'
                yield from measure(p, point, 'heading', 2.96, 18, max(1, int(slot/.32)))
                yield from measure(p, point, 'text', 7.32, 16, max(1, int(slot/.275)))
        else:
            size, _, padding = paired_row_style(page)
            reserved = (len(page.measures)+2)*(padding+size/60)+.20 if paired else 2.94
            lines = 2 if dense else max(1,min(4,int((height-reserved)/.295)))
            yield from measure(key, page, 'implication', 11.28, 16, lines)
            if page.reconciliation:
                for j, extra in enumerate(page.reconciliation.additional):
                    yield from measure(f'{key}reconciliation.additional.{j}.', extra, 'label', 3.74, 13, 1)
            for j, m in enumerate(page.measures):
                if page.layout in ('statement','balances','annual_and_balances','paired_table'):
                    yield from measure(f'{key}measures.{j}.', m, 'label', 3.72, size,
                                       2 if page.layout=='statement' else 1)
                    continue
                if page.layout=='matrix':
                    parts = [v.strip() for v in m.label.split('|')]
                    if len(parts)!=2 or any(line_count(t,1.48,12)>2 for t in parts):
                        raise ValueError('Matrix category or measure label exceeds its native column.')
                    continue
                if j < len(page.chart_measures):
                    width, size = chart_width(page)-.12, 16
                elif page.layout == 'chart_table':
                    width, size = (chart_width(page)-1.13)/(len(page.measures)-1)-.16, 11
                else:
                    width, size = 3.02, 13
                yield from measure(f'{key}measures.{j}.', m, 'label', width, size, 2)


def replace_copy(draft, response, *, standard_only=False):
    pending = {key:(obj, field) for key, obj, field, _ in editorial_fields(draft, standard_only=standard_only)}
    edits = {edit.field:edit.text for edit in response.edits}
    if edits.keys() != pending.keys() or len(edits) != len(response.edits):
        raise ValueError('Text fitting must address exactly the measured fields once.')
    for key, value in edits.items():
        obj, field = pending[key]
        if Counter(figure_tokens(getattr(obj, field))) != Counter(figure_tokens(value)):
            raise ValueError('Text fitting changed numerical evidence.')
        setattr(obj, field, value)


def apply_copy_edits(draft, response):
    replace_copy(draft, response)
    remaining = [key for key, *_ in editorial_fields(draft)]
    if remaining:
        raise ValueError('The proposed shorter copy still exceeds the available slide area: '
                         + ', '.join(remaining))
