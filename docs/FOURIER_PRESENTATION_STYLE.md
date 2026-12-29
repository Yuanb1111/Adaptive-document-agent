# Fourier presentation contract

## Complete-file limit and investment views

The application counts every physical slide against the 20-slide cap, including
the cover, closing artwork and any explicitly requested source tables. The
introduction and analysis retain their independent limits of five and ten.
Earlier body-only settings are still readable in saved analysis data. They do
not increase the new decision edition's total allowance.

The [Chinese investment review](GUIDED_RESEARCH.md) uses 16 questions and
page roles in a reader-selected order. Each PDF gets a fresh reading plan.
The original cover and closing layouts frame the review. The source directory
occupies the left side of the closing layout. Both the writer and reviewers
read the decision brief and the [Chinese slide layout guide](../adaptive_document_agent/skills/fourier-chinese-layout/SKILL.md).
The renderer keeps a metric's colour consistent, balances Chinese lines without
changing approved wording and binds every plotted value to an original cell.

With automatic topic selection, the model chooses which questions matter.
The [decision brief skill](../adaptive_document_agent/skills/fourier-decision-brief/SKILL.md)
is loaded by both the author and the independent reviewer. The model determines
the order, number of reader pages, overview position and allocation of topics.
It chooses a narrative, one to three editable charts, a table or a chart
with a supporting table. A previously reviewed introduction retains its verified facts.
Full years, interim flows and dated balances use separate windows. Signed changes
compare the last two source cells. For rates the change is in percentage points.

Narrative points link to supporting exhibits through their headings or cite
original PDF pages directly. Each exhibit carries physical PDF references and its native
source data in notes. The cover notes store the prior evidence archive and
original briefing basis. Complete extraction and review history stays in the
analysis JSON. A saved deck is reopened to check chart values, periods, table
cells, decision links, archived passages and actual page counts.

For a reviewed checkpoint, use the live runner with `--decision-only`,
`--checkpoint`, the original `--pdf`, and `--export-pptx`. This mode checks the
PDF digest before any model request and stops at the first model, evidence,
independent review or export failure. It does not replay extraction and
historical analysis. Use `--skip-probe` to omit the optional connectivity call.

For an earlier draft, supply `--decision-seed` with a saved DecisionDraft or
its structured-error JSON alongside the original run summary. The runner checks
the source digest and rebinds the evidence before submitting the prior research
for a new plan. No approval carries over. A matching rejected review from the
same run is available to the planner as untrusted feedback.

For an already compiled proposal, use `--decision-resume path/to/compiled.json`
with `--decision-only`. This restores the evidence preflight, paginated copy,
references and exhibits. The application recomputes evidence links and checks
the source, budget and fingerprint before sending a single review request.
Any rejection blocks publication. The draft and the verdict remain separate.

The local runner `python -m scripts.replay_decisions` takes `--root` (the run
archive), a SHA-256 inventory in `--history`, the original `--checkpoint`,
`--pdf` and a fresh `--output`. It validates all saved responses and compiles
the cases in chronological order. Legacy copy corrections identify
specific pages or points from a second hash-checked proposal on the same PDF.
The original stays intact. A previously rejected draft stays rejected. Its
revision must add visible sources and satisfy a real materiality preflight.
Offline previews have no approval and cannot be published by reloading them.

For a failed review-only run, the inventory includes both the archived
`compiled.json` and the real `DecisionReview` response. The checkpoint is an
input, so it does not count as an API response. A separate `coverage_patch`
is bound to both checksums. Its one-based positions address the original
authored pages before pagination. It can revise individual exhibits and
points in place, including adding a point in a vacant slot. It must retain
all existing series and bound observations, add visible evidence, and fit
the reader budget. Original and revised checkpoints are saved separately.
The final independent reviewer receives the revised text and source pages.

Every new decision draft starts with a materiality check. The model receives a directory of physical pages and search
occurrences across the full text. It prioritizes decision questions, selects
pages for full reading and flags disclosures requiring quoted quantities.
These priorities do not specify a slide order. Before independent review, the
application locates citations and numeric evidence in visible content. The
reviewer then checks the substance of those disclosures, any unresolved
questions and other material omissions. Internal coverage notes alone cannot
satisfy the check. The saved review binds the priorities to the source pages.

The preflight also selects specific series or literal evidence for each
material quantitative disclosure. A requirement can name several series and
several exact source spans. All must appear in visible exhibits or points.
For example, a line of credit and its expiry dates may share a source page.
Showing the amount alone leaves both expiry references unresolved. The compiler
rebuilds these locations after pagination and at review and export. An older
checkpoint retains its original evidence rules until explicitly revised.

Qualitative disclosures identify the physical pages of the relevant topic.
The writer links each visible claim to a specific passage on a cited page.
The compiler checks the passage against the page text and records its source
block, text and digest. The reviewer checks the meaning, including whether
the passage establishes a general obligation or a fact about this issuer.
A mixed topic needs separate quantitative and qualitative evidence.

To recover a rejected legacy preflight, run `python -m scripts.replay_decision_agenda`
with the original `--checkpoint`, `--pdf`, run directory `--archive`, diagnostic
file digest `--sha256`, one-based `--qualitative` disclosure positions and a new
`--output` directory. An empty entry must match a single topic and a single
priority with the same pages and `quote_values=false`. The offline check
ends at the last available response. Use `--decision-agenda path/to/agenda.json`
with `--decision-only` to resume drafting. The writer and independent reviewer
must still provide their own responses before export.

An author may quote a date, a fiscal year, a percentage or a signed amount
in a narrative point with physical page citations. Before fitting, the
compiler converts an unambiguous literal to a source reference and records
the original spelling and span. A fiscal year requires an explicit period
or annual heading. A month can expand to its single documented date.
Currency, magnitude, sign and decimal precision must agree. A repeated
amount can use another explicit reference in the same clause only if the
figures are adjacent in the source and identify a single occurrence.
Review still checks what the figure measures and the scope of the claim.

Use `python -m scripts.replay_decision_draft` with `--checkpoint`, `--pdf`,
`--agenda`, the archived `--draft`, its `--sha256` and a fresh `--output`.
The run resolves all original quantities first. Optional `--edits` are a
separate record bound to the draft and agenda checksums. Point edits must
retain existing references in order and can cite only pages in the writer
packet. When a plan lacks a multi-chart exhibit, a table of two or three
matching bar series can become a comparison with the same source measures.
The local preview stays unapproved. A successful replay saves `compiled.json`
for independent review with `--decision-resume`.

Planning and export use the same native layout for reviewed introductory
copy. Two items may share a slide and one long item may occupy several.
Count the physical placements when reserving space and locating exhibits.
On reopening the presentation, compare every original item and continuation
with its visible copy and physical position, then check the exhibit locations
and native links. Every slide counts toward the limit, including the cover
and closing. No filler is required.

If a historical writer used the former logical page count, pass its original
preflight to the draft replay with `--archived-agenda`. The replay accepts a
reservation change only after matching the whole prior packet and checksum.
It recomputes the physical plan and requires a fresh independent review.

For each major omission, a scoped correction names the original review
finding, the existing decision topic and additional visible evidence on an
affected page. At least one new source must address the cited pages directly.
A balance comparison can also use a row on an adjacent page when that table
already contributes to the same exhibit. The compiler checks both dates,
entity, scale and audit status, and preserves the original page for each row.
The amended agenda retains the previous figures and adds the new commitments.

An annual and dated balance table can show up to sixteen measures, with two
independent headers. The compiler reserves space for the actual font and cell
insets. Use a leading audit qualification for a list of dated balances or
label the amounts individually. Keep undrawn facilities separate.

A native statement table can place up to ten monetary rows alongside one
another. One selected row establishes the complete period window. All rows
must share the same reporting basis, entity, currency and scale. A period
without a numeric observation must have an explicit dash in the matching
source column. Preserve that symbol, its location and the raw numeric cells.
Charts continue to require identical period windows.

To check an archived rejection, use `python -m scripts.replay_decision_review`
with the original `--checkpoint` and `--pdf`, the successful draft replay
directory as `--previous`, the archived `--review` and its file `--sha256`,
the separate `--patch` and a new `--output` directory. The historical draft
must match the rejected checkpoint exactly. The output remains unapproved
until a new independent review accepts the revised `compiled.json`. The
replay also saves `review_checklist.json` and verifies every serialized
native table against the presentation that the reviewer will see.

### Delivering a presentation when a rewrite fails

The app keeps the standard presentation and its completed source and
editorial reviews separate from an optional decision draft. If the draft
fails validation or a model response fails, the app discards that draft and
records `standard_presentation_retained`. The standard version must still
pass its own evidence, language, slide budget, native and rendered checks.
An invalid saved approval remains an error. A review-only diagnostic run
still stops at the first failure.

To export an existing, completed analysis locally, run
`python -m scripts.export_reviewed_presentation --pdf input.pdf --checkpoint analysis_data.json --output output/checked`.
Use a new output directory. The exporter verifies the original PDF digest
and the saved reviews. It makes no model requests.

For a PDF without a complete analysis, select **Local source slides only**
before uploading. The app can also offer this reading copy after analysis
or export fails. It uses the PDF's bookmarks or a sample of physical pages.
Enter up to 19 page numbers to choose specific pages. The first slide links
to each selected page. Each slide includes the original image alongside a
verbatim excerpt or an enlarged detail. The reading copy has its own
filename and never changes the analysis or confers an approval.

### Evidence and review boundaries

For a new edition based on a completed analysis, run
`scripts.run_live_checkpoint` with `--decision-only --decision-staged`,
`--skip-probe` and `--export-pptx`. Supply the original PDF and its matching
analysis checkpoint. This mode permits one agenda, one draft and one
independent review in that order. A request for a separate copy edit stops
the run before any such call. After drafting, the runner reopens the saved
checkpoint and renders an unapproved preview in the `offline` directory.
The review can proceed only after local checks pass and its messages and
response schema match the recorded request digest.

New plans record a P0, P1 or P2 priority and decision rationale for each
material topic. A P0 topic needs visible support or a sourced limitation.
The writer selects the page order. One source page can support several
points, but every selected disclosure has its own required evidence IDs.
Python constructs the physical slide count and resolves links from the
series selected for each point. A link cannot be created if those series
are absent, spread across separate exhibits or ambiguous. Direct citations
and exhibit links are reported separately in the review packet.

The matrix layout groups comparable source rows into a native table with
two periods per measure. It validates category membership and column units.
Explicit, unscaled count columns with a verified display unit can appear
beside prices and shares. They retain the original source values and headers.

Independent reviewers record critical, major, minor and suggestion findings.
Critical and major findings prevent release even when the overall acceptance
flag is positive. An explicit rejection, unsupported exhibit, unsupported
claim or material omission also blocks publication. The run ends at that
point. To request a separate model edit of a graded rejection, pair
`--decision-resume compiled.json` with `--decision-repair path/to/verdict.json`.
This requests an edit and a separate independent review. To spend just one
request after an offline correction, use the replay's compiled checkpoint
with `--decision-only --decision-resume path/to/compiled.json --skip-probe`
and `--decision-replay path/to/replay.json`. The runner checks the PDF,
compiled checkpoint, review messages and response schema against the
successful offline run before contacting the model. This mode allows one
independent review and disallows a probe or repair in the same run.
A critical rejection requires investigation before replanning.

### Scope after a graded rejection

The initial review checks the full candidate catalogue for omissions. A graded
revision addresses major and minor findings together on the cited pages.
Suggestions alone cannot authorize edits. The checkpoint binds the parent,
verdict, amended agenda and outstanding corrections. Stable section and point
positions map to the revised pages even when a narrative spans several slides.
When a corrected chart restores the original row name, later edits preserve
that label. A scoped correction cannot introduce unrelated physical pages.

The correction reviewer receives all cited physical pages, the current
proposal, its exhibits and the saved checklist. Discovery candidates and
superseded drafts stay out of this request. Each D entry identifies a required
disclosure. Each R entry identifies a correction with its current location.
Each ID requires exactly one verified result and its basis. Missing, duplicate,
unknown or unresolved checks prevent release. The reviewer must still reject
factual errors, unsupported conclusions and omitted counterevidence that makes
a visible claim or the decision materially misleading. Additional detail
outside the checklist is advisory. A negative verdict always stops the run.

Before review, the exporter reopens the native charts and tables in memory.
Each chart must retain its own label, unit, comparison periods, displayed
change and underlying series. The reviewer sees each visible label beside
the original source row. The saved presentation undergoes the same checks.

New numerical prose uses `[[ID]]` tokens. Each ID denotes a verified
observation or an exact span of the cited physical page. The compiler inserts
the original row label, reporting period, signed digits and unit for a cell.
It stores the writer's template separately and checks the expansion on reload.
Older drafts can use a shortened stock date only when the stated month,
amount, scale, currency, source page and exhibit label identify one dated cell.

Legacy quoted monetary values, percentages, multiples and day counts use one
source-cell check. Each table claim must match the metric, unit, reporting
period, signed original digits and normalized observation. For example, a
percentage of revenue and a monetary amount in the same row occupy separate
columns. Each value in a comparison takes the corresponding period, even
when one interim heading governs a list of years. Textual evidence can still
support literal quotations. If no structured cell exists for a separate
percent header, the original PDF coordinates must place the cell below that
header with a period and a labeled row. The reviewer
receives the matching records alongside original pages. Export rechecks them
after text fitting and rejects stale references or ambiguous matches.

When a cited table labels a line only as a total, a monetary quotation can
also use an independently named cell on another page. The detail group must
identify that metric and its validated components must sum exactly to the
printed total in both the original units and normalized currency. Missing
cells and dashes cannot supply a zero. The period, scale, entity and reporting
basis must agree. A bare year identifies an annual flow. An interim flow
requires the correct duration and period, including a matching source caption
when an end date is spelled out. Both pages are available to the reviewer and
listed in the slide references. No extra observation is added to the analysis.

The renderer measures wrapped text at
the template sizes. When a narrative overflows, it uses the fewest spare pages
that fit all its points, balancing the height of adjacent groups. Continuations
keep the heading, takeaway and point numbering. Each part carries its own PDF
references and exhibit links. An overview inserted after a narrative follows
its last part. When no spare page fits, native text columns can redistribute
width and use a measured type size down to 14 pt. The same dimensions govern
both compilation and export. The reviewer receives this sequence. Only text that
still overflows can enter a single copy-fitting step before review. A failed validation, model
request or review ends the run immediately. The live runner saves each
structured response separately so an export failure preserves the draft.

Generated PowerPoint content follows the colour definitions on pages 18–24 of
`傅利叶基础规范Fourier VI Guidelines_V1.0_20240628.pdf` and the bundled
`FOURIER Light Version Template EN_251217.pptx`. The template's SHA-256 is
`07e054781157620ef205349ce7f1c079ffdedd57b3b075af8eb3fc18e3b58370`.

## Colour sources

`services/fourier_brand.py` is the single source for generated colours. The main
purple is `#7A24FD`; main text is black. Secondary text is `#666666` (60% black).
Surfaces and rules use `#F6F7F7` and `#DBDCDC`. Generated auxiliary colours use
the VI's exact values, including `#AB76FF`, `#F5B923`, and `#20EDF2`, rather
than the slightly different auxiliary values in the template theme. The
template's additional blue `#0086D1` is also supported.

Native charts share this palette. A deterministic map uses the actual series
or slice labels across the whole deck: co-occurring series have distinct colours
and repeated labels retain their colour. Unrelated single-series charts can use
the main purple. This assignment is categorical, not an inferred signal of good
or bad performance. Negative bars retain their fill and signed values. Stacked
and doughnut labels choose contrasting black or white; percentage labels retain
their percentage semantics. Excessive colour requirements fail explicitly
instead of silently repeating colours within a chart.

Original template layouts, masters, image bytes, logo sizes and positions are
preserved. Their embedded artwork and gradient colours are not rewritten.
Source-document pictures are evidence and are not recoloured.

## Reading adjacent charts

Give each panel a metric heading and a unit. When space permits, put the signed
change in purple and its comparison period beside it in secondary text. Show a
margin change in percentage points and label the margin itself with a percent
sign. Keep reported values and signs in the embedded workbook.

Use the same zero-based vertical scale for adjacent single-series charts when
their units, periods, reporting scope and plot height match and their magnitudes
allow both series to remain legible. Mark observed points on trend lines so the
reader can locate the date of a peak or reversal.

## Text and layout

Content headers use Arial Bold 32 pt and purple Arial Regular 18 pt subtitles.
The original header width leaves room for the unmodified template logo. Long
analytical titles may use the planner's existing section heading as the title
and retain the complete claim in the subtitle. The analytical question remains
in notes. The generator does not invent a new heading or shorten a claim.

Standard covers use 36 pt titles and 26 pt subtitles. Overview and commentary
body text is 16 pt, with 18 pt local headings and 16 pt chart headings. Dense
data tables, chart labels and provenance footers retain their smaller functional
type sizes. Wrapping, pagination and continuation pages preserve evidence and
complete supporting copy rather than shrinking text to fit. User-selected image
cover layouts remain a separate explicitly selected illustration layout.

## Export checks

`validate_generated_brand` runs after content preflight. It rejects unsupported
explicit RGB colours in generated slides/charts and native chart series that
depend on automatic Office fills or outlines. This check does not inspect image
pixels or recolour original artwork. Regression tests separately verify label
contrast, repeated-series consistency, native chart values and preservation of
template pictures and their geometry.

The existing local render gate still renders every slide and checks geometry,
page count and evidence preservation. A brand colour check is not a guarantee of
identical rendering in all versions of PowerPoint. Changes to these export rules
invalidate the PPT build cache through `PIPELINE_VERSION`; they do not invalidate
extraction or LLM analysis caches and do not add model calls.
