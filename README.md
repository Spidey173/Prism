# Prism

[![CI](https://github.com/Spidey173/Prism/actions/workflows/ci.yml/badge.svg)](https://github.com/Spidey173/Prism/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![Next.js 15](https://img.shields.io/badge/next.js-15-black)
![PostgreSQL 17](https://img.shields.io/badge/postgres-17%20%2B%20pgvector-336791)

Automated PDF proofing tool for analysts and reviewers that flags conflicting numbers, table math errors, reversed dates, and contradicting claims with page-level highlights.

## Key Features

- Catch conflicting metrics, broken table totals, mismatched percentages, and reversed dates in a single upload.
- Surface semantic contradictions across pages with the exact conflicting spans quoted side by side.
- Click any finding to jump to its highlighted bounding boxes on the source PDF page.
- Track an open-issue health score (`0–100`) and mark findings as confirmed or false positive.

## Tech Stack

Python 3.12 · FastAPI · PostgreSQL 17 (`pgvector`) · PyMuPDF · `pysbd` · FastEmbed · Next.js 15 · TypeScript · `pdfjs-dist`

## Quick Start

Requires Docker and an LLM API key (or `LLM_PROVIDER=ollama` / `fake` for local or dry-run use):

```bash
git clone https://github.com/Spidey173/Prism.git && cd Prism
cp .env.example .env
docker compose up --build -d
docker compose exec api alembic upgrade head
docker compose restart api
```

Open **http://localhost:3000** to upload a PDF (try `samples/phase2_planted_errors.pdf`), or browse the interactive API docs at **http://localhost:8000/docs**.

| Variable | Purpose | Default / Example |
| :--- | :--- | :--- |
| `DATABASE_URL` | PostgreSQL + `pgvector` connection string | Set in `.env.example` (`docker-compose.yml` overrides for container DB) |
| `LLM_PROVIDER` | `openai`, `anthropic`, `gemini`, `groq`, `ollama`, `fake`, etc. | `openai` (auto-detects from provider key env vars) |
| `LLM_API_KEY` | Provider API key (not needed for `ollama` or `fake`) | `""` |
| `LLM_MODEL` | Model identifier for extraction & semantic judging | Provider default (e.g. `gpt-4o-mini`) |

See [Setup & Testing Guide](docs/setup.md) for local macOS setup (without Docker), test/lint commands, and all optional environment variables.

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
