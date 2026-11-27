# Prism

Automated document proofing: upload a text-based PDF and get clickable, evidence-backed consistency issues pinned directly to the source pages.

## What It Does

1. **Parses & Segments PDFs**: Extracts layout-aware sentences and tables (`PyMuPDF` + `pysbd`) with normalized `[x0, y0, x1, y1]` bounding boxes.
2. **Embeds Claims Locally**: Generates 384-dim embeddings (`FastEmbed` `BAAI/bge-small-en-v1.5`) stored in PostgreSQL with `pgvector` HNSW indexing.
3. **Extracts Structured Facts**: Uses a universal, provider-agnostic LLM adapter with cost/rate-limit controls to extract numeric, percentage, and date claims.
4. **Runs Deterministic Checks**: Detects `same_metric_conflict`, `sum_mismatch`, `percent_mismatch`, and `date_order` errors without LLM guesswork.
5. **Judges Semantic Contradictions**: Retrieves top-k similar claim pairs via `pgvector`, filters/caches pairs, and flags contradictions with highlighted spans.
6. **Interactive Proof Viewer**: Displays health score, issue filters, feedback controls (`confirm` / `false_positive`), lazy-rendered PDF pages, and virtualized chunk inspection.

## Tech Stack

- **Backend**: Python 3.12, FastAPI, Uvicorn, SQLAlchemy 2, Alembic, PostgreSQL 17 + `pgvector`
- **NLP / Parsing**: PyMuPDF (`fitz`), `pysbd`, FastEmbed (`BAAI/bge-small-en-v1.5`)
- **Frontend**: Next.js 15, React 19, TypeScript, Tailwind CSS, `pdfjs-dist`
- **Tooling**: Ruff, Pytest, GitHub Actions CI, Docker Compose

## Architecture

```mermaid
flowchart LR
  Web["Next.js Viewer (localhost:3000)"] --> API["FastAPI Routers (localhost:8000)"]
  API --> Services["Services (parse, embed, extract, checks, semantic)"]
  Services --> Repos["Repositories"]
  Repos --> DB[("PostgreSQL 17 + pgvector")]
  Services --> LLM["Universal LLM Adapter (OpenAI / Anthropic / Gemini / Groq / Ollama / Fake)"]
  API --> Files[("Uploaded PDF Storage")]
```

## Folder Structure

```text
.
├── api/
│   ├── alembic/                 # Database migrations (0001..0005)
│   ├── app/
│   │   ├── main.py              # FastAPI entrypoint + lifespan handler
│   │   ├── core/config.py       # Pydantic settings & LLM provider auto-detection
│   │   ├── db/                  # SQLAlchemy engine & session management
│   │   ├── models/audit.py      # ORM models (Document, AuditRun, Page, TextChunk, Fact, Issue)
│   │   ├── repositories/        # Data-access queries
│   │   ├── routers/             # HTTP routes (/health, /documents, /issues)
│   │   ├── schemas/             # Pydantic request/response schemas
│   │   ├── scripts/             # CLI audit runner (audit_sample.py)
│   │   └── services/            # Business logic & deterministic checks (checks/)
│   ├── pyproject.toml           # Python dependencies & Ruff/Mypy/Pytest config
│   └── tests/                   # Unit & health tests
├── eval/                        # 10-PDF evaluation corpus & benchmark scripts
├── samples/                     # Sample PDFs (including phase2_planted_errors.pdf)
├── web/
│   ├── app/                     # Next.js App Router pages & styles
│   └── components/              # AuditWorkspace, memoized PdfViewer & VirtualizedChunkList
├── docker-compose.yml
├── Makefile
└── .env.example
```

## Setup & Environment Variables

Copy `.env.example` to `.env` and configure your database and LLM provider:

```bash
cp .env.example .env
```

Key variables (see [`.env.example`](.env.example) for all options):

| Variable | Purpose | Default |
| :--- | :--- | :--- |
| `DATABASE_URL` | PostgreSQL + pgvector connection string | `postgresql+psycopg:///auditor?port=5433` |
| `UPLOAD_DIR` | Directory for uploaded PDFs | `./data/uploads` |
| `FASTEMBED_MODEL` | Local embedding model | `BAAI/bge-small-en-v1.5` |
| `LLM_PROVIDER` | `openai`, `anthropic`, `gemini`, `groq`, `openrouter`, `ollama`, `local`, `deepseek`, `azure`, `fake` | `openai` (auto-detects from API keys) |
| `LLM_API_KEY` | Provider API key (optional for `ollama`/`local`/`fake`) | `""` |
| `LLM_MODEL` | Model name | Provider default |
| `LLM_MAX_COST_PER_AUDIT_USD` | Hard per-audit USD budget ceiling | `0.50` |
| `LLM_MAX_OUTPUT_TOKENS_PER_MIN` | Optional sliding-window output token rate cap | `None` |

## How to Run

### Option 1: Docker Compose

```bash
cp .env.example .env
make up
make migrate
```

### Option 2: Local (macOS)

1. Start PostgreSQL 17 with `pgvector` on port `5433` and apply migrations:
   ```bash
   make db-local
   make migrate-local
   ```
2. Install API & Web dependencies:
   ```bash
   cd api && python3.12 -m venv .venv && source .venv/bin/activate && pip install -e '.[dev]' && cd ..
   cd web && npm install && cd ..
   ```
3. Run the API and Web servers in separate terminals:
   ```bash
   make dev-api   # http://localhost:8000
   make dev-web   # http://localhost:3000
   ```

- **Web UI**: http://localhost:3000 (upload [`samples/phase2_planted_errors.pdf`](samples/phase2_planted_errors.pdf) to test planted errors)
- **Interactive API Docs (Swagger)**: http://localhost:8000/docs
- **Health Checks**: `GET /health` and `GET /health/db`

## How to Test & Lint

```bash
make test-unit   # Fast unit tests (no database required)
make test        # Full pytest suite (requires PostgreSQL + pgvector on port 5433)
make lint        # Ruff linter across api/
make typecheck   # TypeScript type check across web/
make eval        # Phase 4 10-PDF evaluation harness (fake_llm mode, $0 cost)
```

## Known Limitations

1. **Unruled tables**: `pdf_parser.py` relies on PyMuPDF's `find_tables()` (`lines_strict` fallback), so completely borderless tables are parsed as plain text.
2. **Short/antonym semantic claims**: `is_claim_like()` filters very short sentences (<55 chars or <8 words) and cosine similarity < `0.70`, which can miss short same-page or antonym contradictions.
3. **Newline splits in `pysbd`**: `pdf_parser.py` joins blocks/pages with `\n\n`, causing 2 pre-existing sentence-splitting test failures in `api/tests/test_pdf_parser.py`.
