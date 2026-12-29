# Adaptive Document Intelligence Agent

Analyse one PDF in Streamlit and turn its findings into a report and an editable PowerPoint. The agent selects analyses from the evidence it finds. Each chart links back to its underlying observations and PDF pages.

## Quick start

Use Python 3.11 or later. From the repository root, run the following in PowerShell. On macOS or Linux, activate the environment with `source .venv/bin/activate` on the second line.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

1. On [IPO Insight](https://ipo-insight.streamlit.app/), click **Upload** or drop one PDF to start. No login or API key is required for sponsored uploads. Document content goes to OpenAI. Upload only material you may share. On a self-managed installation, configure the provider in the sidebar.
2. Open **分析设置** before uploading to choose the report structure, set a focus or review the proposed pages. Sponsored uploads default to **16 页投资研究（中文）**. Choose **自动选题** for an outline based on the document and your language instructions.
3. Download the editable deck and generate the PDF report. Open **分析数据与其他格式** for Markdown, CSV and JSON. The **模型用量** table shows per-model input and output tokens and estimated costs, including when analysis stops. Verified PowerPoint export requires a local slide renderer such as LibreOffice Impress.

[零基础上手手册 (中文 PDF)](static/IPO_Insight_Quick_Start_CN.pdf) · [Report customization](docs/REPORT_CUSTOMIZATION.md)

## Models and privacy

Use the sidebar for a single session, or copy [.env.example](.env.example) to `.env` for local defaults. Set `LLM_PROVIDER` and `LLM_MODEL` together. When switching providers, clear the example’s DeepSeek `LLM_BASE_URL` or replace it with the intended endpoint.

| Mode | Provider setting | Connection |
| --- | --- | --- |
| Cloud | `openai`, `deepseek`, `gemini`, `openrouter` | Set `OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `GEMINI_API_KEY`, or `OPENROUTER_API_KEY` for the chosen provider. It receives the selected document content. |
| Local Only | `ollama` | Start Ollama with an installed model and set `LLM_BASE_URL=http://localhost:11434`. |
| Local Only | `openai_compatible` | Start a local server such as vLLM and set its endpoint, e.g. `LLM_BASE_URL=http://localhost:8000/v1`. |

Click the lightning bolt beside **Model** to turn Fast on for supported OpenAI models. Click it again to use your project's default speed. Set `OPENAI_FAST_MODE=true` to start with Fast enabled. Fast pricing varies by model. [OpenAI Fast pricing](https://openai.com/api-fast-mode/)

Set `LOCAL_ONLY=true` for either local configuration. Model requests are restricted to loopback endpoints, and a local failure stops the run. Keep API keys out of Git. Public deployments use visitor keys by default with `PUBLIC_DEPLOYMENT=true`. Operators can [enable sponsored uploads](docs/FOURIER_STREAMLIT_UI.md#deployment) with a private Streamlit secret. This fixes the OpenAI routes and shares a US$5 ceiling across requests for the same PDF.

## How analysis works

The [16-page investment review](docs/GUIDED_RESEARCH.md) uses a configurable set of research questions. The agent locates relevant sections in each PDF, reads the surrounding explanations and selects rows from the original tables. For sponsored uploads, Luna drafts the 12 research pages. Sol writes the investment summary and conclusion using the cited passages and original rows. Terra independently checks financial evidence and challenges both decisions. Luna, Terra and Sol must approve the same version of every slide. The deck uses the Fourier template, editable exhibits and page references. Speaker notes include original excerpts and cell coordinates.

The parser extracts page text and tables into observations that retain raw values, units, periods and source locations. The model uses the shared `LLMGateway` to select and explain useful analyses. Python performs the calculations and checks units, periods and evidence. Before export, PowerPoint checks the slide contents and renders each page to check layout. [Architecture and data model](docs/MASTER_PROMPT.md)

Digital text and tables provide the best coverage. The app flags pages that need OCR. Bundled OCR and extraction of values from chart images are planned extensions. Ambiguous table alignment can block verified export.

## Development

The Python suite uses generated PDFs and mock model responses. Run it without provider credentials. The browser component tests use Node.js 22.

```sh
python -m pip install -r requirements-dev.txt
python -m pytest
node --test tests/test_completion_notification_frontend.mjs tests/test_progress_timer_frontend.mjs
```

[Evaluation protocol](docs/EVALUATION_PROTOCOL.md) · [Engineering notes](docs/) · [Contributor instructions](AGENTS.md)
