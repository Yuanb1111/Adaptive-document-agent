# FOURIER Streamlit interface

This interface runs through the existing `streamlit run app.py` entry point.
It does not require Sites, a JavaScript build, a database, or an additional
service. Streamlit theme settings live alongside the existing production
watcher settings in `.streamlit/config.toml`.

## User flow

1. The sponsored page has a combined FOURIER mark, a link to the
   [Chinese quick start](../static/IPO_Insight_Quick_Start_CN.pdf), and one
   native PDF uploader. No login, provider selection or API key is required.
   Check the OpenAI disclosure before uploading. Other deployments keep
   their existing connection controls and Local Only rules.
2. A single PDF starts analysis automatically. To change the research
   focus or enable page review, expand **分析设置** before uploading.
   The default [16 页投资研究（中文）](GUIDED_RESEARCH.md) assigns a research
   question to each page. **自动选题** lets the model plan the topics.
   Changing the focus or structure after upload can initiate a new analysis.
3. The progress bar reaches 100% only after a verified PowerPoint payload
   is available. The two primary actions save the deck and generate the PDF
   report. **分析数据与其他格式** contains Markdown, CSV and JSON.
4. **模型用量** shows input and output tokens, estimated costs by model,
   and totals per currency on completed and stopped jobs. It uses the
   current task's receipts, including retries. Other visitors' requests
   and application cache hits are excluded. Missing counters stay unknown.
   Open **查看调用明细** to download the request CSV.
5. If analysis stops, the page shows one explanation, an explicit retry
   where available and links for retained data and diagnostics. Users can
   inspect evidence or adjust completed output from collapsed sections.

Rebuild the guide with `python tools/build_ipo_quick_start.py` using
ReportLab, PyMuPDF and installed fonts. The deployed app serves the static
PDF directly. The generator is independent of analysis and model calls.

## Brand and implementation

- White and `#F6F7F7` surfaces, black text, and `#7A24FD` primary actions.
- Original combined logo paths from the supplied VI; see `ui/assets/README.md`.
- Web charts reuse `services/fourier_brand.py` colors. Evidence and values are
  unchanged. Existing PPT category color mappings are preserved.
- Roboto / Source Han Sans CN font stacks with system fallbacks. No external
  font, image, or stylesheet requests are introduced.
- Custom HTML is limited to presentational cards; dynamic source strings are
  escaped. Uploads, controls, status, tabs, and downloads remain native widgets.
- CSS uses semantic roles and Streamlit `data-testid` selectors rather than
  generated class names. Recheck styling when upgrading Streamlit.

## Elapsed time

`Current stage` measures the current major workflow phase, using identities in
`ui/processing_stages.py`. Page batches, parallel completions, scoring counters,
translation retries and informational status copy update the visible message
without restarting that phase clock. A genuine phase change starts a new phase
timer; an explicit new analysis attempt resets both clocks. Unknown status text
inherits the current phase; new workflow callers may supply an explicit
`stage_id` to `ProcessingProgress.update`.

The browser retains one monotonic clock anchor per mounted attempt instead of
rebasing it on each server poll. Superseded timer callbacks and stale phase or
attempt snapshots cannot overwrite the current timer. Completion and failure
freeze the values, preserving the last displayed second across delivery jitter.
Component keys and reserved height remain stable to avoid scroll flicker.
These timers do not advance the progress percentage or issue model requests.

## Deployment

Use `PUBLIC_DEPLOYMENT = "true"` on public sites. This isolates documents
and model caches by session. By default visitors bring their own keys.
An ordinary `OPENAI_API_KEY` or `LLM_API_KEY` does not enable shared billing.

### Sponsored uploads

In the app's **Settings → Secrets** on Streamlit Community Cloud, keep existing
settings and add the following private TOML section. Put the root setting before
any section header and keep just one copy. Replace the placeholder with the
OpenAI key from the operator's local environment. Never commit the value or
the local `.env` file. [Streamlit Secrets](https://docs.streamlit.io/deploy/streamlit-community-cloud/deploy-your-app/secrets-management)

```toml
PUBLIC_DEPLOYMENT = "true"

[ipo_insight]
sponsored = true
openai_api_key = "<operator OpenAI key>"
```

After saving, check the app in a new session. **招股书分析** should be
visible with no credential, endpoint, model or Fast controls. The upload
notice explains where the content goes. Choosing **仅生成原文幻灯片**
does not call a model. Local Only settings disable sponsorship. To return to
visitor keys, remove the private section and leave public deployment enabled.

With the investment outline, Luna reads the source, drafts the 12 research
pages and reviews coverage. Sol writes the summary and conclusion and checks
consistency across the deck. Terra verifies sources and financial definitions
and independently challenges both decision pages. All three review the same draft.
With automatic topic selection, Terra checks metric definitions and targeted
corrections. Sol plans the report and reviews key decisions.
Only the fixed OpenAI Standard text route can use the operator's key.
Every physical request reserves an upper bound before transmission.
Reservations include parallel calls, scope review, retries and later edits.
The hosted transport measures the full outgoing Standard text request before
it sends anything. For up to 12 plain role/content messages in a packet of
at most 200,000 bytes, it reserves one input token per UTF-8 byte plus
72,000 tokens for framing. It uses the larger of the wire length and the
reserialized JSON length, including the response schema and escape sequences.
The entire permitted completion is reserved as well. Larger Luna requests
keep the full context reservation. Terra and Sol reject oversized packets.
This calculation preserves the downstream review allowance and never assumes
a cache hit. An earlier request without a receipt retains its original hold.
The ledger settles against response counters at the
[published rates](https://developers.openai.com/api/docs/pricing/).
Missing receipts keep their reservations. Optional retries stop at US$4
and a request that could take the ledger over US$5 cannot start.

The limit applies per PDF byte digest across sessions using the same ledger.
It is **not an account-wide cap**. Distinct files can each spend up to US$5.
Set provider project controls appropriate for a public site. The SQLite
directory defaults to `~/.ipo-insight/budgets` and stores only digests and
request accounting data. Keep it outside public static directories.
Deployments with persistent storage can set `IPO_INSIGHT_BUDGET_DIR` to
a private, shared, SQLite-compatible directory. Streamlit Community Cloud
[can discard local files](https://docs.streamlit.io/develop/concepts/connections/connecting-to-data).
An upload after storage replacement has a new ledger. Independent replicas
without shared storage cannot enforce a lifetime total for the same bytes.

### Verify the sponsored route locally

The live driver uses one model by default. Pass `--sponsored` to use the
upload policy with Luna as the base model, Terra and Sol for their assigned
operations, and the same presentation limits. This sends document content
to OpenAI and incurs API charges. Use the existing private ledger directory
for this PDF and a new output directory for each run. Keep the key in the
local environment or private environment file.

```shell
python -m scripts.run_live_checkpoint --fresh --sponsored --provider openai --model gpt-6-luna --no-openai-fast-mode --skip-probe --report-outline investment-review --workers 3 --pdf input.pdf --env .env --output output/sponsored-run --export-pptx
```

Omit `--report-outline investment-review` for automatic topic selection.
Add `--strict-cold` to require isolated prompts with zero cached input tokens.
Check `run_summary.json` for completion, PowerPoint QA and
`resolved_model_calls`. The base model field alone cannot establish which
models participated. Check the stage, operation, returned model and status
of each call in `llm_usage.json`. A run that stops before report planning
may have no Sol receipt. The cumulative `document_budget.json` includes
earlier requests and outstanding reservations in the same ledger.
