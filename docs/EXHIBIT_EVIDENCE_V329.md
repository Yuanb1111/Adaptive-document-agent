# Source subjects for dimensionless comparisons in v329

A fact plan can name the displayed metric as `inventory turnover` while
the cited event starts with `The inventory turnover decreased`. The
declaration identifies the metric. The full printed phrase identifies
the owner of the change at its original page offsets.

## When the two references can differ

The additional check applies only to a declared causal graph with two
dated, bare decimal levels in a dimensionless series. The author must
explicitly name the complete metric. Its tokens must match both displayed
row names and resolve to one occurrence at the recorded location in the
event. Matching preserves punctuation and uses the existing rules for case
and whitespace.

The event must start with either `our` or `the` followed by whitespace,
the metric and whitespace before the direction. A short label cannot
establish whose figures `its` or `their` refers to. The existing check for
fully declared subjects is unchanged. A qualification, an additional owner,
an intervening modifier or a partial name fails this check. The event must
match the cited text at the same page and offsets. The statement boundary
check still guards against a clipped qualification.

## What travels with the evidence

The original declaration stays in the plan and attribution record.
Both endpoints and the writing input use the full subject sliced from
the original event. The graph is checked against both forms of the name,
including the selected cause and its siblings. The existing checks still
require complete link coverage, the same physical row, distinct columns,
corresponding dates, compatible units, printed precision and direction.
Publication reconstructs the binding from the retained declaration,
observations and source pages and compares it to the saved evidence.

## Offline verification

~~~powershell
python -m pytest tests/test_exhibit_ratio_subject.py tests/test_exhibit_ratio_levels.py
~~~

The tests compare full and short declarations, exercise another metric
with line breaks, follow a nested attribution through composition and
publication, and reject changes to the source, graph and physical cells.
For a private replay, freeze the previous implementation and archived
answers, reproduce the rejection and compare both runs from the same
PDF. Stop at the first missing answer. Acceptance of the fact packet
leaves wording, independent review and final presentation checks pending.
