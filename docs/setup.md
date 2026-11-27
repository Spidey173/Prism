# Setup, Environment Variables & Testing

## Local Setup (macOS without Docker)

1. Install and start PostgreSQL 17 with `pgvector` on port `5433`:
   ```bash
   brew install postgresql@17 pgvector
   make db-local
   ```
2. Create the Python virtualenv and install API dependencies:
   ```bash
   cd api
   python3.12 -m venv .venv
   source .venv/bin/activate
   pip install -e '.[dev]'
   cd ..
   ```
3. Configure `.env`, apply migrations, and install web dependencies:
   ```bash
   cp .env.example .env
   make migrate-local
   cd web && npm ci && cd ..
   ```
4. Start both servers in separate terminals:
   ```bash
   make dev-api   # http://localhost:8000 (Swagger at /docs)
   make dev-web   # http://localhost:3000
   ```

## Full Environment Variables

See [`.env.example`](../.env.example) for defaults.

| Variable | Description | Default |
| :--- | :--- | :--- |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | Docker PostgreSQL credentials | `auditor` |
| `DATABASE_URL` | SQLAlchemy + psycopg connection URL | `postgresql+psycopg:///auditor?port=5433` |
| `UPLOAD_DIR` | Directory where uploaded PDFs are stored | `./data/uploads` |
| `MAX_UPLOAD_BYTES` | Maximum upload size in bytes | `50000000` |
| `MAX_PDF_PAGES` | Maximum page count per PDF | `500` |
| `EMBEDDING_DIM` | Embedding vector dimension | `384` |
| `FASTEMBED_MODEL` | Local FastEmbed model name | `BAAI/bge-small-en-v1.5` |
| `LLM_PROVIDER` | Provider preset (`openai`, `anthropic`, `gemini`, `groq`, `openrouter`, `ollama`, `local`, `vllm`, `lmstudio`, `deepseek`, `mistral`, `together`, `azure`, `fake`) | `openai` |
| `LLM_API_KEY` | API key (auto-reads `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, etc.) | `""` |
| `LLM_MODEL` | Model name override | Provider default |
| `LLM_API_BASE` | OpenAI-compatible or Anthropic base URL | Provider default |
| `LLM_INPUT_USD_PER_MILLION` / `LLM_OUTPUT_USD_PER_MILLION` | Token pricing for cost tracking | `0` |
| `LLM_MAX_COST_PER_AUDIT_USD` | Hard USD budget ceiling per audit run | `0.50` |
| `LLM_MAX_OUTPUT_TOKENS` | Output token cap per LLM request | `800` |
| `LLM_MAX_OUTPUT_TOKENS_PER_MIN` | Optional sliding-window output token limit per minute | `None` |
| `LLM_TIMEOUT_SECONDS` | HTTP request timeout per LLM call | `90` |
| `SEMANTIC_TOP_K` | Nearest sentence neighbors queried per claim | `5` |
| `SEMANTIC_SIMILARITY_THRESHOLD` | Minimum cosine similarity for semantic candidate pairs | `0.70` |
| `SEMANTIC_MIN_CHUNK_DISTANCE` | Minimum same-page chunk separation for semantic pairs | `12` |
| `SEMANTIC_MAX_PAIRS_PER_AUDIT` | Maximum candidate pairs judged per audit | `50` |
| `SEMANTIC_CONFIDENCE_THRESHOLD` | Confidence below which semantic issues are flagged for review | `0.75` |
| `NEXT_PUBLIC_API_URL` | API base URL used by the Next.js frontend | `http://localhost:8000` |

## Testing, Linting & Evaluation

```bash
make test-unit   # DB-free unit tests (checks, normalization, LLM adapter, retries)
make test        # Full pytest suite (requires PostgreSQL + pgvector on port 5433)
make lint        # Ruff linter across api/
make typecheck   # TypeScript type check across web/
make eval        # Phase 4 10-PDF evaluation harness (fake_llm mode, $0 API cost)
```
