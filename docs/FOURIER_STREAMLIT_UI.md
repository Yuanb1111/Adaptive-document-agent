# FOURIER Streamlit interface

This interface runs through the existing `streamlit run app.py` entry point.
It does not require Sites, a JavaScript build, a database, or an additional
service. Streamlit theme settings live alongside the existing production
watcher settings in `.streamlit/config.toml`.

## User flow

1. Sites with **Research team** in the sidebar cover the cost of model calls.
   Visitors can upload directly. On other sites, configure a model and
   session-only API key in the sidebar.
2. Enter an optional analysis focus, optionally enable page-scope review,
   and upload one PDF. Automatic analysis and explicit retry behavior remain
   unchanged. Changing the focus/model after upload changes the analysis scope.
3. Follow the existing completion events. 100% is shown only after a verified
   PowerPoint payload is returned. An export failure keeps the PPT unavailable.
4. Download PowerPoint from the primary result card. Other report/data formats,
   export diagnostics, and rebuild actions remain available in expanders.
5. Explore the original result tabs. The overview additionally shows available
   document summaries, reporting periods, and the first three findings in report
   order. Sources retain the original text and provenance metadata.

The homepage cover is explicitly illustrative. It is not a preview of a
generated deck, and there are no invented company metrics or sample results in
the product. Presentation content continues to be selected from the actual PDF.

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

After saving, check the app in a new session. **Research team** should be
visible with no credential, endpoint, model or Fast controls. The upload
notice explains where the content goes. Choosing **Local source slides only**
does not call a model. Local Only settings disable sponsorship. To return to
visitor keys, remove the private section and leave public deployment enabled.

Luna reads the source and produces drafts. Terra checks metric definitions
and targeted corrections. Sol plans the report and reviews key decisions.
Only the fixed OpenAI Standard text route can use the operator's key.
Every physical request reserves an upper bound before transmission.
Reservations include parallel calls, scope review, retries and later edits.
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
