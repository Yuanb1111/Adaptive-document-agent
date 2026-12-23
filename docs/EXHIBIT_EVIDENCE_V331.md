# Event subjects and interrupted explanations in v331

## Which movement owns a cause

The facts request asks the model to copy the subject of the selected event,
including its determiner and qualifiers. In a recovery comparison, the words
before the recovery verb must match the declared subject. A nearby sentence
may describe a different movement using a similar name. Its subject cannot
stand in for the subject of the recovery. The checks on the two dated levels,
any reported rate and any coordinated interval still apply.

## One dated observation

An explicit source name such as “Our project grants” can refer to a
displayed row named “Project grants”. This additional check applies to a
declared graph with a single period. Only an initial “our” or “the” may
account for the difference. The rest of the name must match the complete
metric at the start of the event and immediately precede the direction.
The original subject, including its spelling, line breaks and page offsets,
stays on the endpoint. The submitted plan keeps the author's declaration.

The new path checks a direct, unqualified change verb followed by the
reporting period. It requires the original table cell, row and column,
consistent raw and normalized data, and the matching calendar evidence.
A change without a quoted level retains one reported observation. It
provides no starting amount, implied delta or additional comparison.

The statement must contain an explicit attribution and all its direct
reasons. Parallel reasons can share the same literal link. A later list
marker cannot be appended to the attribution words to create a new link.
An omitted reason, detached label or separate continuing offset prevents
this binding.

## A reason split over two pages

The single-period path accepts two explicitly cited body fragments in
reading order on consecutive physical pages. The first contains the event,
date, link and start of the explanation. A reason must cross the boundary
between words. The continuation must begin with lowercase text and reach
the actual sentence ending. Each citation is checked against the original
page before locating any role.

Whitespace can separate the fragments. A printed folio needs a matching
style and consecutive number on the next page. A running title must be
an isolated, repeated uppercase line at the top of both pages. Additional
body text, a different heading, a missing page or a heading-only citation
blocks the join. The validator never substitutes another passage ID.

The resolver uses the two cited fragments for a single graph search. It
projects the result back to physical offsets before returning. A role on
one page retains its usual `Reference`. A role crossing the break has a
`ContinuedReference` with separate `first` and `second` references. This
also applies to an anchor inside a split reason. Both passage IDs and
both original quotations are required at publication. Rebuilding the
graph checks the margins again, including intervening text outside the
stored quotations.

This bounded path does not cover multi-page comparisons, an event split
over pages, or a change in section or owner at the break.

## Offline verification

~~~powershell
python -m pytest tests/test_exhibit_event_subject.py tests/test_exhibit_page_break.py tests/test_exhibit_recovery_evidence.py
~~~

For an archived replay, keep the original answer immutable. First compare
its rejections with the prior implementation. Exercise corrected subjects,
body references and shared links on separate copies, then check the physical
ranges again after serialization. Only a fresh model response can establish
whether the revised instructions improve the author's choices.
