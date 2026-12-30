# Operation-level reasoning policy

## Structured completion capacity

As of v321, effort selection and completion capacity have separate versioned
policies. The gateway plans capacity from the current messages and response
schema before sending a structured request. An operation name alone no longer
selects a token limit. The earlier operation limits below describe historical
versions.

### Question-led research

The [investment review](GUIDED_RESEARCH.md) builds a separate set of permitted
question keys and physical page numbers for each reading window. The gateway
uses that window's native schema where supported and within schema capacity.
Text adapters receive the same readable pages and question keys. Both paths
validate the result locally. A native failure cannot switch the provider or
fall back to a free-form response. A corrected response receives the original
evidence and field-specific feedback.

On the sponsored route, Luna writes the research pages. Sol writes
`OutlineSynthesis` and `OutlineConclusion` from the underlying cited
passages, selected financial rows and any explicitly requested rechecks.
Decision writers can only cite passage IDs present in the supplied material.
The closing decision is drafted first so the opening can check the same
conditions against the original passages. A disputed companion draft is left
out until it has been rewritten. The research page completion limits are
16,384 tokens on the initial pass and 24,576 on a reviewer-requested rewrite.
The visible copy still has the same layout bounds. Both decision pages retain
8,192 tokens each.
The coverage, source and decision reviewers operate on a single immutable
version. Terra sees complete cited pages and independently challenges Sol's
two decision pages with the full narrative for context. The decision reviewer
sees the complete narrative, cited passages and original exhibit pages. Work
is split only between questions. Within the size limit, questions sharing
source pages can be checked in the same packet. The packet planner retains
all questions, orders each group by slide position and selects the candidate
with the fewest packets, breaking ties by total encoded bytes.

One coverage request per pass reconciles every reading lead with the complete
slide set and returns one verdict per slide. The planning call has a 10,240
token limit for page selections, cross-checks and their decision questions.
The coverage limit is 1,536 tokens per slide in the original packet,
with an 8,192 floor and 32,768 ceiling. Each coverage
request for the 16-page outline therefore reserves 24,576 tokens, including
reasoning and structured verdicts. Source and decision batches retain
6,144 tokens for up to eight questions and 8,192 for larger batches. The three
reviewers share admission limits, the deadline and the cumulative document
ledger. A truncated response cannot count as approval.

### Serial metric review on the sponsored route

A single worker can receive a long metric inventory even when the response
for each term is short. In runs allowing corrections, the resolver groups
assignments by expected reply size. Each request includes the same document
context and the full vocabulary. The assigned names and reference-only names
are separate JSON arrays, so line breaks inside a label stay inside that label.
Only an assigned original name can supply a mapping for that batch.

The planning allowance per term is 32 tokens plus one per four UTF-8 bytes,
rounded up. Groups target at most 8,192 tokens, keeping a single longer name
intact. The workflow requests a ceiling of at least 3,072 tokens, with 1,024
tokens over the assigned estimate. The gateway can impose a lower limit.
This estimate affects the requested completion capacity only. Billing still
reserves the full outgoing limit, input bound and protected review funds.
Length failures keep the existing bounded split recovery. Parallel, personal
and stop-on-first-error requests keep their prior capacity policies.

### What the gateway measures

- The local input estimate includes message framing and one copy of the
  schema. It uses three UTF-8 bytes per estimated token plus framing overhead.
  Actual input and output counts remain the provider's own counters.
- The visible answer estimate uses the JSON keys, required and optional
  fields, enumerations, lengths, arrays, alternatives and local references in
  the request schema. Repeated objects use typical occupancy. External
  references are never fetched. Work and recursion limits keep estimation
  bounded. A limited estimate is marked in the usage record.
- The gateway retains at most 192 recent samples in memory. Reasoning samples
  match the selected provider, model and applied effort mode. Visible lengths
  additionally match the stage and operation. Estimates use the upper decile
  with a larger margin for small samples. Changes in input scale and answer
  shape have bounded influence on the reuse of previous measurements.
  Unsupported requests to disable thinking use the default reasoning prior.
- A length stop supplies a lower bound on total consumption. Its truncated
  prefix contributes no example of a complete visible answer. Missing
  reasoning counters remain unknown. Failed transports, application cache
  hits and inconsistent counts contribute no samples. The history holds no
  messages, source quotes, responses, credentials or document identifiers.

### First requests and sparse reasoning history

From v322 the planner adds a margin for unreduced reasoning. For a new
task it reserves one extra copy of the input and schema reasoning estimate.
The margin decreases in proportion to `1 / sqrt(1 + n)`, where `n` counts
non-truncated samples with a measured reasoning count for the same provider,
model, reasoning mode, stage and operation. Other tasks can still affect the
route estimate, but cannot shrink or inflate this margin. The usage record
exposes `reasoning_samples` and `reasoning_margin` before hard limits apply.

Explicitly disabled, minimal and low reasoning keep their reduced estimates.
An unsupported request to reduce effort does not qualify. The margin leaves
the visible answer estimate and the model's effort setting unchanged. In
strict mode an insight length stop surfaces the original error immediately.
Only runs allowing recovery can split a failed batch into smaller requests.

### Automatic budgets when the first error ends the run

Since v327, structured requests with `stop_on_first_error` and unreduced
reasoning keep at least the reasoning estimate for the same request on an
empty gateway. The estimate depends on the current input size and JSON shape.
A sequence of inexpensive batches can reduce the learned margin without
removing this protection. A larger observed demand or a truncated response
can raise the estimate further.

For these requests the fresh estimate is the initial reasoning estimate,
rounded up, plus an equally sized first-request margin. The planner takes
the larger of that floor and the learned reasoning demand, then adds the
visible answer estimate. It recomputes the floor for each request, so a
small batch does not inherit a previous large batch's limit. This rule has
no document, provider or operation-specific thresholds.

The usage field `reasoning_floor` records the floor before clipping. It is
zero for explicitly sized requests, reduced reasoning or runs that allow
recovery. Caller, workflow, model and context limits still apply. A shortfall
means the allocation cannot cover the estimated demand. Cache identity
includes the floor and budget policy version, independent of the observed
sample counts.

For an offline incident check, reconstruct each request using only earlier
usage records. Compare the limit sent to the local adapter with the recorded
limit, then supply that request's archived response. A larger allocation
demonstrates extra capacity. Replaying a recorded length stop must still
fail validation immediately, even if the new allocation has room left.

### What is enforced

The planner estimates reasoning and visible JSON separately, adds any
application reserve and rounds automatic requests up to a multiple of 128.
The automatic application ceiling is 32,768 tokens. Explicit caller limits
are retained, including larger caller allocations. Declared output and
remaining context capacity can lower either kind of allocation. Exact,
already loaded official route metadata may supply these bounds. No model
discovery runs during planning. Unknown capacities remain unknown.

The transport receives **one shared limit**. The two components are planning
estimates. Neither is an independently enforceable quota. A model can spend
the entire limit on reasoning. The gateway still rejects a length stop,
including one containing syntactically complete JSON. A rejected token cap
cannot be removed in a compatibility retry.

Source selection, supplementary reads and format-only repair use the actual
request being sent. A permitted reread after truncation needs more capacity
and stops if the previous request already reached its ceiling. Candidate
scoring reserves space for the current decision count. In strict mode the
bounded presentation workflow can use its existing aggregate allowance for
one request, with no second attempt. Other explicit multi-attempt contracts
keep their per-attempt caps. Planning itself triggers no model calls.

### Diagnostics and cache identity

Inspect `reasoning_policy.budget` for estimated input, estimated shape,
sample counts, requested reasoning and visible demand, planned allocations,
ceiling, limiting constraint and shortfall. The final wire allowance is
`reasoning_policy.output_token_limit`. Compare these with the separate usage
counters and finish reason. No estimate is a billing record or a guarantee
that a subsequent answer will complete.

The structured application cache includes messages, schema, route,
policy versions, reasoning options, declared constraints and hard limits.
Learning from a completed response does not invalidate that same validated
response. A cache hit does not enter the observation history. A new gateway
starts with no observations.

## Effort controls and policy history

The gateway distinguishes bounded retrieval/format and editorial operations from analysis,
without changing prompts, response validation, routing, credentials or privacy:

- `IntroductionPages` in `presentation` and `BriefSourcePages` in `report` reduce
  reasoning when the exact configured model and transport support it
- The single existing format-only repair attempt uses the same reduction policy
- The new `OutlineCopyEdit` operation in `report` applies the existing
  opt-out reduction only to the exact official Luna route. It requires
  an explicit edit scope, frozen row selection and at least one locked
  comment. If only one allowed comment fails local validation of an
  otherwise valid research draft, a strict editor can use the remaining
  attempts to patch that comment. For measured overflow alone, the same
  route can shorten one or two existing comments with the headline,
  exhibit and at least one other paragraph frozen. All checks run again.
  Whole rewrites, new comments, exhibit selection, initial writing,
  editorial checks, decision pages and all three independent reviews retain
  their existing settings. This separate operation has its own cache key.
- Policy v12 preserves default reasoning for `SelectedExhibitCopy` when
  `stop_on_first_error` is enabled. The former operation-specific ceilings
  were replaced by the shared planner in v321.
- Policy v11 adds `SourcePrioritySelection`: it only ranks the already validated
  finding catalog and emits one membership/order choice. `OwnedSourcePage`,
  `RetainedPriorityCoverage`, all independent page reviews and the final whole
  report source review preserve provider-default reasoning. Privacy, exact-route
  capability guards and the existing reasoning opt-out remain unchanged.
- Policy v10 adds `PriorityPagePatch` and `RetainedPageRevisions` in
  `presentation` to the bounded editorial set. The former receives fixed
  reviewer-owned membership and order; the latter receives exact owned copy
  spans, source rows and frozen inputs. Both still require deterministic
  validation and a fresh independent source verdict. Initial source-authored
  selection, selection coverage and final retained-page source review preserve
  provider-default reasoning. The existing `provider_default` opt-out, official
  endpoint checks, privacy, output limits and correction counts remain intact.
- `TopicCoverageReview` in `presentation` uses the same opt-out reduction. Its
  bounded output must contain explicit evidence decisions rather than spend
  the entire token allowance on internal reasoning. Full point context,
  source validation and the 24-batch, 36-call ceiling remain required; incomplete
  coverage remains unresolved and cannot certify business acceptance.
- `ExecutiveBriefPatch` preserves provider-default reasoning for source-bound
  claim and qualification corrections, as described below.
- Since v212, `BriefMeaningReview` preserves provider-default reasoning too.
  A real report continuation showed its reduced-reasoning reviewer assigning a
  comparative column's unaudited qualifier to the next interim period despite
  the supplied column inventory. Brief writing, quantity repair and deterministic
  validation retain their existing policies and limits.
- Since v213, `AuditSourceDiscovery` in `report` preserves provider-default reasoning.
  Real `.935` continuation showed reduced-reasoning navigation selecting oversized
  source ranges even after exact page-cost feedback. Its operation cache identity
  changes without affecting other selectors. The page budget and one selection
  correction remain unchanged.
- Since v212, `AuditScopeDraft` and `AuditScopeReview` preserve provider-default
  reasoning, reversing their v193 inclusion in the simple-operation reduction.
  Real `.209` retries repeatedly produced incorrect source ownership with reasoning
  disabled; the same model and evidence passed with default reasoning. This changes
  only these two request-policy identities, leaving unrelated caches and editorial
  reductions intact. Building and independently checking assurance bindings still reconcile
  literal period/unit evidence, scope, table/column ownership and exact counterparts,
  including evidence against proposed unknown dispositions.
  Audit batches contain at most three exact target measures. Complete source
  pages, exact counterpart row/header/unit proofs, independent assurance review,
  Python value/period/unit/page checks and unknown dispositions remain required.
  The reasoning change preserves output limits and correction budgets. In v194,
  reviewer format/ID repair is counted separately from substantive writer correction;
  each has one allowance per batch and drafts remain capped at three (see
  [audit correction budgets](AUDIT_REVIEW_BUDGET_V194.md)). No provider-specific
  reasoning override is added for these two operations. Their
  identities change within policy v9; unrelated operation caches remain reusable.
  The existing strengthened unknown-review contract is unchanged. Approvals produced under it can be
  revalidated and reused independently of transport capacity failures.
- `TakeawayCorrection` uses the same opt-out reduction and a 2,000-token output
  bound. It rewrites only a withheld conclusion from its selected evidence;
  strict compilation must succeed before the conclusion is restored.
- `SummaryEditorialDraft`, `CompactSummaryDraft` and `CompactSummaryReview`
  use the same opt-out reduction. `SummaryReadBatch` now uses it for bounded
  structural reading and source-span capture. Complete line assignment, literal
  source ownership, numerical checks and independent compact-part meaning review
  remain required.
- In v147, initial owned-source synthesis, audience meaning
  selection/correction, physical-budget review
  and incremental coverage decisions use the configured editorial reduction too.
  These operations still decide meaning through the model and retain their full
  independent source, quantity, qualification, coverage and physical-page gates.
  This avoids spending tens of thousands of reasoning tokens before emitting a
  bounded decision. Analytical discovery, resolution, insight generation and
  initial topic selection retain their existing policies. The explicit
  `provider_default` opt-out and exact route/capability checks remain effective.
  In v189, `IntroductionAudienceReview`, `SummaryLayoutPages` and
  `PhysicalBudgetSelection` also use the configured editorial reduction. The
  model still judges meaning, source qualifications and importance; current-draft
  binding, independent review, quantity/coverage validation and native physical
  measurements remain mandatory. Output capacity and repair budgets are unchanged.
  `provider_default` opts out. The existing exact model/endpoint guards apply.
  Their changed per-operation policy is part of each cache key; the common policy
  version remains v9 so unrelated extraction and analytical requests stay reusable.
- `SemanticCandidateScores` uses the opt-out reduction for bounded ranking of
  the supplied evidence-backed candidate set. Global context, explicit rationales,
  incomplete-decision quarantine and LLM semantic selection remain unchanged.
- `ReportPlan` in `report` and `VisualSelection` in `presentation` use reduced reasoning.
  `ExecutiveBrief` and `ExecutiveBriefPatch` preserve provider-default reasoning.
  These operations reconcile new source claims, assurance ownership and material
  counterevidence during source-bound report retries. Their existing source, numerical and
  independent meaning checks still apply. Per-operation cache identities capture
  the changed policy without invalidating unrelated analytical caches.
- Semantic resolution, analytical topic selection, insight generation,
  `IntroductionDraft`, unknown operations and plain text generation keep defaults
- The existing `discovery_thinking` setting remains independent and unchanged

`LLM_SIMPLE_TASK_REASONING=reduced` is the default. Set `provider_default` to opt
out for selectors, repairs and editorial operations. A separate operation context preserves compatibility
with custom clients that implement only `request_context(stage=...)`; ContextVars
restore the original policy after errors, nested requests and concurrent requests.

## Capability and endpoint safety

For direct DeepSeek, verified IDs `deepseek-flash`, `deepseek-v4-flash` and
`deepseek-v4-pro` use `extra_body.thinking.type=disabled`. Optional `deepseek/`
transport prefixes retain the exact configured model. Accepted endpoint variants
are HTTPS `api.deepseek.com` at the root, `/v1` or `/beta`, without custom ports,
userinfo, queries or fragments. This capability list is independent of prices.
The configured alias `deepseek-flash` remains unchanged; this patch does not
substitute a model or guess which future version an alias resolves to.

For direct OpenAI, the exact documented model `gpt-6-luna` (optionally prefixed
`openai/` for transport) supports low effort and defaults to medium. The verified
declaration therefore requests `reasoning_effort=low` for the existing bounded
simple operations even when LiteLLM is not loaded or its model catalog is stale
or incomplete. The official declaration takes precedence over stale SDK flags;
it never grants capabilities to another model, future snapshot, provider or
custom endpoint. It is scoped to HTTPS `api.openai.com/v1` with no custom port,
userinfo, query or fragment. The existing opt-out, analytical operations,
independent meaning reviews, routing and strict validation remain unchanged.

Other OpenAI models, Gemini and OpenRouter use `reasoning_effort=low` only when the exact model's
already-loaded LiteLLM catalog entry positively declares low-effort support and
lists `reasoning_effort` in `supported_openai_params`. The catalog must also declare
a higher default (`medium`, `high`, `xhigh` or `max`). Disabled, minimal, low and
unknown defaults are preserved. Except for the verified exact Luna declaration,
missing/stale capabilities, unknown/new
model IDs, generic compatible endpoints, Ollama and local models receive no new
options. Policy lookup reads only static declared metadata: it does not initialize
LiteLLM or call SDK capability/model-info helpers, which can perform dynamic I/O.
If the SDK is not yet loaded, requests without the verified exact Luna declaration
conservatively keep defaults. There is no cloud fallback. Updating a model name
alone never grants capabilities beyond the independently verified declaration.
Incomplete LiteLLM catalogs may therefore leave other capable models unchanged.
The bounded runtime compatibility retry remains the safety net for a specifically
identified unsupported option; metadata alone is not a guarantee of acceptance.

Policy version, selected operation, routing, requested options and possible repair
policy are part of structured-cache identity. Each provider attempt records the
bounded reasoning options sent to LiteLLM. Usage records retain requested and
applied options and an explicit compatibility-downgrade status when a specifically
rejected option is removed for the single compatibility retry. “Applied” describes
the successful LiteLLM request, not an assertion about server-internal behavior;
provider-reported reasoning token counters remain the observed evidence.
For conditional LiteLLM compatibility errors, only the explicit rejection clause
identifies removable options. A temperature rejection's explanation can mention
`reasoning_effort` as advice; that does not remove an otherwise supported low
effort. The single compatibility retry and native structured-error checks remain
bounded and unchanged.

## Sources and verification

Reviewed 2026-10-02:

- [DeepSeek thinking controls](https://api-docs.deepseek.com/guides/thinking_mode/)
- [DeepSeek V4 model IDs](https://api-docs.deepseek.com/news/news260424/)
- [LiteLLM Gemini effort translation](https://docs.litellm.ai/docs/providers/gemini)
- [LiteLLM OpenRouter adapter](https://docs.litellm.ai/docs/providers/openrouter)
- [LiteLLM GPT-6.1 effort limits](https://docs.litellm.ai/blog/gpt_6_1_sol)

Verified for the exact Luna declaration on 2026-10-15:

- [GPT-6 Luna effort support and medium default](https://developers.openai.com/api/docs/models/gpt-6-luna)
- [OpenAI deployment checklist: low effort for bounded extraction and routine rewriting](https://developers.openai.com/api/docs/guides/deployment-checklist)

Regression tests use mocked provider responses and synthetic capabilities only.
They cover exact routing, safe opt-outs, both selector operations, preserved
complex operations, repair/context restoration, concurrency, cache invalidation,
compatibility downgrade auditing and local/credential isolation. No paid requests
or live generation latency/quality claims are part of this verification.

v111 also records bounded output budgets in the structured-cache policy identity:
candidate scoring 6,000 tokens, Summary reading 12,000, compact drafting/review
8,000 each. These apply through the provider adapter; an explicit caller token
limit takes precedence. Truncation remains an error with bounded recovery, never
permission to accept incomplete JSON or invent missing evidence.

v113 raises only candidate scoring's ceiling to 12,000 tokens. Its unchanged
40-candidate batches can now bisect down to single complete candidates, instead
of stopping after three splits with five candidates still present. The output
limit is already part of the gateway cache identity; other operation policies
and their cached successful responses retain their existing identities.
