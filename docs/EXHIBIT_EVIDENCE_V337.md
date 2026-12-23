# Evidence and topic selection in v337

The facts request identifies the subject of each prospective judgment and its limitation. The second request writes the sentences. A long draft in a subject field can consume the available character budget before the model finishes naming the issue.

## Generation and validation

The schema places the cited passages, analytical role and any required contrast before the subject. The writer should select one concise, complete noun phrase with its essential scope. The full cited evidence stays available for the subsequent writing step. Moving a field in the schema preserves the required field set, the submitted values and the stored plan order.

Both topic fields keep the existing 1–200 character range and alphabetic content requirement. The generated pattern exposes the whitespace boundary to structured generation and excludes embedded line breaks and unfinished separators. Local validation also rejects a trailing three-dot ellipsis. These checks do not establish semantic completeness on their own. A well-formed label still needs valid passages, an admissible contrast and the usual downstream review.

The model must submit the complete subject itself. The application does not trim, shorten, complete, substitute or resubmit invalid text. An invalid subject stops the entire facts request before driver validation or writing. Changing the subject in a separate simulation can expose other independent errors.

## Reasons and relationships

The writer first declares the event and branches, then selects a branch and finally quotes an anchor from its reason. A directed node needs its complete measure. A qualitative node needs a distinctive phrase from its own reason. The original event subject cannot supply a missing reason.

An effect link contains the words connecting the two changes. A series basis requires the literal connection to a complete list of paired levels. A discussion of fluctuations alone does not establish that connection. Existing evidence checks remain responsible for verifying each declaration.

## Regression checks

`tests/test_exhibit_topics.py` checks both schema routes, multilingual labels, exact length limits, malformed endings, passage retention, publication records and a mixed batch that must stop at the offending field. Offline archive replays keep the original response separate from single-field and fully independent mock answers. A successful simulation is evidence about the local checks only.
