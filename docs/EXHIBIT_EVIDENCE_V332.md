# A single measured change in v332

The author chooses the event, its reporting period and its explanation.
The verifier must tie all three to the quoted text and the selected table cell.
For example, a source may refer to “our local order processing days” while
the table row reads “Local orders processing days”.

## Required evidence

The measured event must begin with its complete subject. An immediately
preceding “our” or “the” can be witnessed by the quoted event if a declaration
uses the shorter, inflected noun phrase. The submitted name remains unchanged.
The event needs an affirmative movement verb, “to”, one closing quantity
with its unit and one reporting period. Extra changes, hedges, omitted
conditions and ambiguous quantities prevent binding.

The closing quantity must match the raw cell at its recorded precision,
unit, scale and normalized value. The date must resolve to the selected
column, including the closing date for an opening window. Both the table
and the sentence must be on the same page. A wrapped label must meet the
original header and body lines, including any numbered footnote. The raw
grid and reconstructed cells must agree.

## When a modifier changes number

Only one internal word may differ by a regular singular or plural form.
The opening and closing words of the metric must stay intact. This case
needs additional evidence from the same quoted paragraph.

* The immediately preceding sentence must name the same owner and use the
  complete table spelling. It must state independently dated annual levels.
* Each earlier level must match its own physical cell in consecutive columns
  on the same row. The earlier series must follow its own reported direction.
  Its last column must immediately precede the selected column.
* A competing observation under either name for the selected period,
  a different entity or a change of category prevents the match.

Earlier levels serve only to identify the measure. The selected event
retains one observation, its literal source name, quantity and period,
with the original page offsets. No starting level, difference or comparison
is derived. The current explanation must cover its own attribution and
every declared cause. A shared link may introduce a relative clause only
when the source gap contains the preposition and the next reason begins
with the relative pronoun.

The same resolution runs during planning, compilation and publication.
Changing a stored amount, source passage or table after writing invalidates
the binding. The evidence requirements for unmeasured changes and the
two-page disclosure path remain separate.

## Offline tests

~~~powershell
python -m pytest tests/test_exhibit_measured_event.py tests/test_exhibit_event_subject.py tests/test_exhibit_adjoining.py tests/test_exhibit_page_break.py
~~~

Use an immutable copy of each archived answer. Compare the request
sequence, response schemas, budgets, source context and submitted plans
with the frozen baseline. A replay that reaches the wording schema verifies
the fact gate only. Record any independently supplied test wording separately.
