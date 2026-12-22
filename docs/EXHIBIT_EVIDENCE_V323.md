# Exhibit evidence in v323

The fact request precedes all exhibit wording. The author chooses the meaning of
each claim and supplies literal source references. Python checks those choices,
preserves the original submission and stops a strict batch if any exhibit fails.

## Table membership

For each selected finding, `table_contrasts` lists any proven detail and closing
total pairs in the supplied passages. Each option carries the two printed labels
and their passage IDs. The initial request and fact corrections use the same
rules. Choosing a pair triggers an independent check against the current page,
table, displayed observations and periods. Publication checks the evidence again.

Sectioned tables retain their heading and closing-total checks. A table without
an internal heading can have a whole-table total when all of these hold.

- The original grid has at least two distinct detail rows and ends with a single
  bare `Total`. There are no intermediate groups, deductions or continuations.
- The unit, date headers, complete row boundaries and all raw cells agree with
  the original page. Any preserved extraction snapshot must agree with the grid.
- Each date column has a matching displayed observation for the chosen row,
  including its literal amount, currency, scale, table ID and cell provenance.
- In every column the exact sum of the printed detail amounts equals the
  printed closing amount. Missing markers, rounding differences and unexplained
  annotations block this proof.

The proof stores `section_row = None` and the actual detail and total indices.
This path covers dated monetary amounts. It cannot establish a relationship
to a footnoted cumulative amount spanning several periods. If there is no
eligible pair, the author can still describe a limitation supported by the
individual row. A separately cited joint name in prose retains its own checks.

## Attribution

When an event locator covers a complete statement about a dated parent and
its components, a single explicitly named component may be located within
that statement. The amount and direction must belong to the same bounded
clause as the named component. The link and reason must be distinct contiguous
parts of that attribution. Existing graph, comparison, amount, sign, currency
and offset checks apply to the resolved spans. The original declaration and
the precise source offsets survive into publication.

An operating cause requires its own literal half or quarter within the activity.
One cited sentence must support the subject, selected endpoint, activity and
timing together. Fact validation and copy binding share this source check.
A reporting date alone cannot serve as operating timing.

## Offline verification

The synthetic regressions use unrelated sample measures and mocked gateway
responses. Run them from the repository root with the development dependencies.

```powershell
python -m pytest tests/test_flat_table_components.py tests/test_exhibit_graph_components.py tests/test_exhibit_activity_scope.py
```

For an archived incident, keep the original responses and page evidence local
and immutable. Compare each submitted fact separately and the whole strict
batch against the same evidence. Test independently authored examples in a
separate packet. Reintroduce each rejected declaration on its own to verify
that the batch still stops before wording. Passing that boundary establishes
fact eligibility only. Wording, rendering and final presentation checks require
separate verification.
