"""An authored short lead and optional cited supporting paragraph, never an automatic truncation."""
import re


BRIEF_COPY = r"""
Use a concise slide plus a distinct supporting note where needed. In an evidence, introduction or
risk comment, point.text has one or two complete paragraphs separated by a single JSON newline \n.
The first paragraph is printed on the slide. The second, if needed, is published in the speaker
notes and in the full written report. Both are independently reviewed. Never insert a newline in
a label, headline, synthesis or conclusion. For a detailed answer, ALWAYS separate the secondary
detail. Aim at 55–78 Chinese characters for each of two leads or 38–52 for three, one finding and its material
qualification. Never repeat a grid. Use a short topic label. Put supporting itemisations, secondary
comparisons and explanatory mechanics in the second paragraph. Keep exact dates, names, units and
citations for both. End each paragraph with 。 and use the same point's references and source_names
for both. Never leave a condition for interpreting the first paragraph only in the second. The lead
and exhibit must stand on their own: keep the decision, its magnitude or direction, denominator,
scope, as-of qualifier, major counterevidence and limiting assumptions visible where relevant.
All explicit requirements must be answered across the slide and its supporting notes. Reserve the
detail for substantiation, never a qualification that would make the visible wording misleading.
When correcting the second paragraph alone keep the first verbatim. Keep the combined field under
270 characters. Preserve the newline during edits. A request to correct a detail is no reason to
duplicate it on the slide. Do not add peripheral claims simply to populate the notes.
When two original rows from a comparable grid jointly answer the question, select both for a chart.
For instance, show the resources available and the obligations they must meet on the SAME basis.
For a requested chart use display=chart with two rows from choices on one chartable axis of
three to five periods when that comparison is meaningful. Put related table_only entries,
printed gaps or other dates in a separate cited observation. Do not lose an otherwise useful
paired comparison merely to fit an incidental series. When exact side-by-side values of many
rows are central to the question, keep the table. Never chart an unsupported or mixed series.
Complementary trends can be placed side by side with the analysis beneath them. Link the findings:
explain the relationship, its size, what drove it and the condition under which it could change.
Do not mix unrelated topics, substitute a generic profitable/loss-making observation for a
liquidity assessment, or add a second measure solely to occupy space.
"""

READ_COPY = """
A point's text is the slide lead. A field named speaker_detail is an authored supporting paragraph
published in the slide notes and full report, with the SAME point references. In a raw proposal a
single newline separates them. Check every fact, proper name and condition in BOTH, including the
note even when the lead alone is correct. The slide must give an intelligible answer and every
limitation necessary to interpret its claims. Check the official forecast, monetary scope and
decision against the displayed exhibit and lead. Detailed supporting breakdowns and secondary
evidence may be given in speaker_detail only. They still count towards the requested analysis.
Never require repeating such a detail on the slide unless its absence makes a visible statement
misleading. Audit-only evidence_note, original quotes and leads are not authored answers.
When a visible exhibit identifies a column's audit status, that marker applies to that column
in the same comparison. Repeating it in a comment on the same exhibit is optional. Still check
each figure and date. A marked column from a different table, or a comparison without the
exhibit, needs its own qualification. Never treat an unmarked column as audited or unaudited.
"""


_ESCAPED_BREAK = re.compile(r"(?<=[。！？])\\n")


def authored_breaks(page, kind):
    """Decode one double-escaped paragraph boundary only in a new, unreviewed proposal.

    Leave ordinary backslashes, quotes, original evidence and the raw gateway reply alone.
    A decision has no notes. Mixed or repeated separators need a rewrite, not a guess.
    """
    if kind not in {"evidence", "introduction", "risks"}:
        return page
    changed = None
    for index, point in enumerate(page.points):
        text = point.text
        if (text.count(r"\n") != 1 or "\n" in text or not _ESCAPED_BREAK.search(text)):
            continue
        if changed is None:
            changed = page.model_copy(deep=True)
        changed.points[index].text = _ESCAPED_BREAK.sub("\n", text)
    return changed if changed is not None else page


def slide_text(text: str) -> str:
    return text.partition("\n")[0]


def detail(text: str) -> str:
    return text.partition("\n")[2]


def check_paragraphs(text: str, kind: str) -> None:
    if _ESCAPED_BREAK.search(text):
        raise ValueError("Remove any literal escaped newline. Decisions must be one paragraph.")
    if "\n" not in text:
        return
    parts = text.split("\n")
    if (kind not in {"evidence", "introduction", "risks"} or len(parts) != 2
            or any(len(p) < 5 or p != p.strip() or not re.search(r"[。！？.!?][）)】]?[”’」』]?$", p)
                   for p in parts)):
        raise ValueError("Use one complete slide paragraph plus at most one complete supporting paragraph "
                         "separated by a single newline. Decisions must be one paragraph.")


def display_point(point) -> dict:
    item = dict(label=point.label, text=slide_text(point.text))
    if supporting := detail(point.text):
        item["speaker_detail"] = supporting
    return item
