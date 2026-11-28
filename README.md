# Prism

[![CI](https://github.com/Spidey173/Prism/actions/workflows/ci.yml/badge.svg)](https://github.com/Spidey173/Prism/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Next.js 15](https://img.shields.io/badge/next.js-15-black)
![PostgreSQL 17](https://img.shields.io/badge/postgres-17%20%2B%20pgvector-336791)

Automated PDF proofing tool for analysts and reviewers that flags conflicting numbers, table math errors, reversed dates, and contradicting claims with page-level highlights.

## Key Features

- **Rule-based checks (`services/checks/`):** Flag conflicting metrics (`same_metric_conflict`), broken table sums (`sum_mismatch`), mismatched percentages (`percent_mismatch`), and reversed start/end dates (`date_order`).
- **AI-assisted semantic review (`semantic_audit.py`):** Embeds claim-like sentences locally with FastEmbed, retrieves similar candidates via `pgvector`, and judges contradicting clauses with quoted spans.
- **Interactive proofing workspace (`web/`):** Click any finding to jump to highlighted bounding boxes on the source PDF page, filter by detector or type, and mark issues **Confirm** or **False positive** to update the `0–100` open-issue health score.
- **Incomplete-audit protection:** If AI extraction or semantic batches fail or hit rate/cost limits, the UI withholds the `100 / 100` score and lists which checks did not finish.

## Tech Stack

Python 3.12 · FastAPI · PostgreSQL 17 (`pgvector`) · PyMuPDF · `pysbd` · FastEmbed · Next.js 15 · TypeScript · `pdfjs-dist`

## Prerequisites

- **Docker:** Docker + Docker Compose (`docker compose`), **or**
- **Local macOS:** Homebrew `postgresql@17` + `pgvector`, Python `3.12`, and Node.js `22+`
- **LLM provider:** A cloud API key (OpenAI, Anthropic, Gemini, Groq, OpenRouter, DeepSeek) or a local OpenAI-compatible model server such as [Ollama](https://ollama.com/) (`LLM_PROVIDER=ollama`)

## Quick Start (Docker)

1. Copy the example environment file and configure your LLM provider in `.env`:

   ```bash
   git clone https://github.com/Spidey173/Prism.git && cd Prism
   cp .env.example .env
   ```

2. Build and start PostgreSQL 17 (`pgvector`), the FastAPI backend (runs `alembic upgrade head` automatically on startup), and the Next.js frontend:

   ```bash
   docker compose up --build -d
   ```

3. Open **http://localhost:3000** to upload a PDF (such as `samples/phase2_planted_errors.pdf`), or browse **http://localhost:8000/docs** for the API schema.

## Local Setup (macOS without Docker)

See [docs/setup.md](docs/setup.md) for all environment variables.

```bash
brew install postgresql@17 pgvector
make setup   # creates .env and api/.venv, installs API + Web deps, starts Postgres on port 5433, runs migrations
make dev     # starts FastAPI (localhost:8000) and Next.js (localhost:3000)
```

| Variable | Purpose | Default / Example |
| :--- | :--- | :--- |
| `DATABASE_URL` | PostgreSQL + `pgvector` connection string | `postgresql+psycopg:///auditor?port=5433` (`docker-compose.yml` overrides for container DB) |
| `LLM_PROVIDER` | `openai`, `anthropic`, `gemini`, `groq`, `ollama`, etc. | `openai` (auto-detects from provider key env vars) |
| `LLM_API_KEY` | Provider API key (not needed for `ollama` or `local`) | `""` |
| `LLM_MODEL` | Model identifier for extraction & semantic judging | Provider default (e.g. `gpt-4o-mini`) |

## Checks & Evaluation

```bash
make lint        # Ruff linter across api/
make typecheck   # TypeScript type check across web/
make test-unit   # DB-free unit tests (matches CI)
make test        # Full pytest suite (requires local PostgreSQL + pgvector on port 5433)
make eval        # 10-PDF evaluation harness using the deterministic test stub ($0 API cost)
make eval-real   # 10-PDF evaluation harness against your configured .env LLM
```

See [eval/RESULTS.md](eval/RESULTS.md) for the live-model benchmark (`real_llm:groq/qwen/qwen3.8-27b`: `11` TP / `0` FP / `6` FN across 10 synthetic PDFs; `0` false positives on 3 clean documents, `0/3` on `date_order` where the model omitted dates during extraction). Run `make eval` for the deterministic `fake_llm` test-stub check (`14` TP / `0` FP / `3` FN at `$0` cost).

## Privacy, Cost & Known Limitations

- **Single-user / no authentication:** There is no login, access control, or document delete UI. Anyone who can reach the server or has a document UUID can view or download that PDF (`/documents/{id}/file`) or submit feedback.
- **Data privacy:** Uploaded PDFs are saved on disk (`UPLOAD_DIR`). Unless you configure a local model (`LLM_PROVIDER=ollama`, `local`, `vllm`, or `lmstudio`), extracted sentences and table contents are sent to your configured third-party LLM provider.
- **PDF & detection limitations:**
  - **No OCR:** Scanned or image-only PDFs without a text layer are rejected.
  - **Unruled tables:** Borderless tables without vector lines are parsed as plain sentences rather than structured tables, so `sum_mismatch` will miss them.
  - **Semantic filtering:** Short sentences (`< 25` chars), repeated headers, and low-similarity antonym pairs (`< 0.70` cosine similarity) may be filtered out before judging.
  - **AI accuracy:** LLM extraction and semantic judging can miss real errors (for example, `qwen/qwen3.8-27b` missed all 3 date-order cases in `eval/RESULTS.md`), produce false positives, or skip batches on provider rate limits. Evaluation documents in `eval/corpus/` are small synthetic PDFs, not a substitute for human-labeled real-world documents.
- **Spend cap requires token pricing:** `LLM_MAX_COST_PER_AUDIT_USD` defaults to `0.50`, while `LLM_INPUT_USD_PER_MILLION` and `LLM_OUTPUT_USD_PER_MILLION` default to `0`. Set your model's per-million token prices in `.env` for estimated spend tracking and budget cutoffs to take effect.

## Architecture

```mermaid
flowchart LR
  Web["Next.js PDF Viewer (localhost:3000)"] --> API["FastAPI Routers (localhost:8000)"]
  API --> Services["Audit Pipeline (Parse -> Embed -> Extract -> Checks -> Semantic)"]
  Services --> DB[("PostgreSQL 17 + pgvector")]
  Services --> LLM["LLM Provider Adapter"]
  API --> Files[("PDF Storage Volume")]
```

Read [Architecture & Pipeline Details](docs/architecture.md) or visit **http://localhost:8000/docs** for the interactive OpenAPI schema.
