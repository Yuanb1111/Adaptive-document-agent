# Adjoining comparisons and quantified contributions in v330

## Sharing a closing level

A source can report a change from one annual level to another and
then state that the same measure fell or rose **to** a third level.
The author must cite both complete statements, explicitly identify the
measure, and select the later event and its own attribution. A closing
value by itself cannot establish the opening value or the reason.

The validator checks two consecutive sentences within one paragraph.
The subjects, direction verbs, level units and year labels must be
explicit. Each of the three levels must match its printed precision
and its own physical observation. The periods must be consecutive
years in consecutive columns of one series. The column headers supply
the fiscal closing dates. A skipped column, changed subject, intervening
revision or figure, missing witness or ambiguous row prevents the binding.
The earlier cause may refer to its own closing year. Any resumed
attribution or offset must remain accounted for in the source passage.

The physical row, original grid, extraction snapshots and page must
agree. A local header must identify the ordered years and closing dates
without competing units. When a table carries a monetary default from earlier material,
the validator also requires a consistent default across the table, a
matching unit in the row name and in each quoted level, and no competing
unit in the local header. Only the row name may wrap in this check.
The printed values must stay together on the same line.

Both comparisons have their directions checked against their own
endpoints. The series retains the first statement and all three levels
with the original page offsets. Only the last two levels and the later
attribution enter the selected comparison.

## Identifying a signed contribution

The planning instructions ask for the selected measure itself as the
anchor of a signed change. The validator requires the anchor to contain
the entire measure at its original position within the selected reason.
This allows a longer original quotation covering the measure. A partial
overlap or a later explanation alone fails both planning and phrasing.
The validator never moves an anchor or edits a submitted plan.

For a direct, explicitly quantified monetary contribution to a forward
two-level comparison, the total and component have separate checks.
The subject must identify the original row or table context. Any stated
rate must agree with the total at the printed precision. The contribution
needs a distinct, uniquely named physical row in the same table, using
the same entity, dates, currency and scale. Its sign and quoted amount
must agree with the difference of its own original cells. Conflicting
currency markers and unsupported numeric expressions fail validation. Publication
reconstructs these claims from the retained plan and source evidence.

## Offline checks

~~~powershell
python -m pytest tests/test_exhibit_adjoining.py tests/test_exhibit_signed_amount.py
~~~

The synthetic cases exercise publication, serialization and changes to
the declarations, source text, physical columns and raw cells. For an
archived run, compare the submitted plan unchanged before trying a
separate control with a different anchor. Keep the two results separate.
Only a new response can show whether the revised instructions guide a
model to the intended anchor. Offline fact checks leave final writing,
independent review and presentation quality unverified.
