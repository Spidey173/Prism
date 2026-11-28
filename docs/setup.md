# Setup, Environment Variables & Testing

## Local Setup (macOS without Docker)

1. Install PostgreSQL 17 with `pgvector` (once):
   ```bash
   brew install postgresql@17 pgvector
   ```
2. Run one-command setup (creates `.env`, Python `.venv`, installs API + Web deps, starts Postgres on port `5433`, and runs migrations):
   ```bash
   make setup
   ```
3. Start both servers (API at `http://localhost:8000`, Web at `http://localhost:3000`):
   ```bash
   make dev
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
| `EMBEDDING_MODEL` | Local FastEmbed model name (`FASTEMBED_MODEL` fallback) | `BAAI/bge-small-en-v1.5` |
| `LLM_PROVIDER` | Provider preset (`openai`, `anthropic`, `gemini`, `groq`, `openrouter`, `ollama`, `local`, `vllm`, `lmstudio`, `deepseek`, `mistral`, `together`, `azure`, `fake`) | `openai` |
| `LLM_API_KEY` | API key (auto-reads `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, etc.) | `""` |
| `LLM_MODEL` | Model name override | Provider default |
| `LLM_API_BASE` | OpenAI-compatible or Anthropic base URL | Provider default |
| `LLM_INPUT_USD_PER_MILLION` / `LLM_OUTPUT_USD_PER_MILLION` | Token pricing for cost tracking (must be non-zero for `LLM_MAX_COST_PER_AUDIT_USD` to enforce a cap) | `0` |
| `LLM_MAX_COST_PER_AUDIT_USD` | Hard USD budget ceiling per audit run (requires non-zero token prices above) | `0.50` |
| `LLM_MAX_OUTPUT_TOKENS` | Output token cap per LLM request | `800` |
| `LLM_EXTRACTION_MAX_TOKENS` | Tight output token cap for fact-extraction calls | `500` |
| `LLM_EXTRACTION_BATCH_TOKEN_BUDGET` | Approximate input token budget per extraction batch | `1800` |
| `LLM_EXTRACTION_CONCURRENCY` | Max concurrent fact-extraction LLM calls | `4` |
| `LLM_DISABLE_THINKING` | Disable reasoning/thinking mode during extraction if supported | `true` |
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
make test        # Full pytest suite via api/.venv (requires PostgreSQL + pgvector on port 5433)
make lint        # Ruff linter across api/
make typecheck   # TypeScript type check across web/
make eval        # 10-PDF evaluation harness (fake_llm mode, $0 API cost)
```
