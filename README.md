# Prism

Automated document proofing: upload a PDF and get clickable, evidence-backed issues pinned to its pages.

## Run with Docker

Copy `.env.example` to `.env`, then run `make up` and `make migrate`. The API is at http://localhost:8000, health at `/health`, database health at `/health/db`, and the web scaffold at http://localhost:3000.

## Run without Docker (macOS)

Install PostgreSQL 17 with pgvector. Set its port to `5433` before starting it so it can run alongside another local PostgreSQL instance. Homebrew's data directory is usually `/opt/homebrew/var/postgresql@17` on Apple Silicon and `/usr/local/var/postgresql@17` on Intel; edit `postgresql.conf` in that directory and set `port = 5433`. Then create the local database and enable the extension:

```bash
brew install postgresql@17 pgvector
brew services start postgresql@17
export PATH="$(brew --prefix postgresql@17)/bin:$PATH"
createdb -p 5433 auditor
psql -p 5433 auditor -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

Copy `.env.example` to `.env`. Its local `DATABASE_URL` uses the current macOS username over the local PostgreSQL socket on port 5433. `make db-local` starts PostgreSQL 17 and creates/enables the database extension; use it only when you intend to start that service. In one terminal, install and run the API:

```bash
cd api
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
cd ..
make migrate-local
make dev-api
```

In another terminal, run the web app:

```bash
cd web
npm install
npm run dev
```

The API is at http://localhost:8000 and the web app at http://localhost:3000. `make migrate-local`, `make dev-api`, `make dev-web`, and `make test` cover the remaining local workflows. Run `make test` after applying migrations and starting PostgreSQL because `/health/db` checks the live database.

## Phase 1: upload and sentence viewer

Install the API dependencies from `api/` and the web dependencies from `web/` using the commands above. Apply the new sentence-segment migration before launching the API:

```bash
cp .env.example .env
make migrate-local
```

Start `make dev-api` and `make dev-web` in separate terminals, then open http://localhost:3000. Upload a text-based PDF. The upload response creates a document and audit run; the API parses and embeds it in a synchronous FastAPI background task. The page shows ingestion progress, then a PDF viewer and a sentence chunk panel. Clicking a chunk highlights the corresponding word rectangles. The percentage-based overlay follows the rendered page at each zoom level.

The first audit downloads the FastEmbed model `BAAI/bge-small-en-v1.5` if it is not cached. A PDF with no text layer fails with a message that OCR is not available. The included [sample report PDF](samples/sample_report.pdf) has abbreviation/number examples, a sentence continuing across a page break, and an empty page. Regenerate it after installing API dependencies with `api/.venv/bin/python samples/create_sample.py` from the repository root.

Parser test coverage includes normalized bounding boxes, pysbd sentence boundaries (`Fig. 3`, `Inc.`, `e.g.`, `12.5%`, `$1.5M`, and a sentence ending in a number), multi-line sentences, cross-page sentence segments, rotated pages, empty pages, and scanned-PDF detection. Run the full suite with `make test` (requires PostgreSQL + pgvector on port 5433 for `/health/db`), or run the standalone unit tests listed under Testing & CI without a database.

The upload endpoints are `POST /documents`, `GET /documents/{id}/status`, `GET /documents/{id}/file`, and `GET /documents/{id}/pages/{n}/annotations`. Duplicate content hashes reuse completed or in-progress runs, while re-uploading after a failed run starts a fresh audit run. Upload size and page limits are controlled by `MAX_UPLOAD_BYTES` and `MAX_PDF_PAGES`.

## Phase 2: facts and deterministic issues

Apply the Phase 2 migration, configure any LLM provider in `.env` (or set environment variables), and start the API and web app:

```bash
make migrate-local
# Configure your preferred LLM provider in .env or via standard environment variables:
# OpenAI, Anthropic, Gemini, Groq, Ollama, vLLM, OpenRouter, DeepSeek, or Fake
make dev-api
```

In another terminal run `make dev-web`, then upload a text-based PDF at http://localhost:3000. The audit extracts table-aware numeric/date facts, runs deterministic checks, and shows findings in the right-hand Issues feed. Use an issue's evidence links to navigate across cited pages. The API includes `GET /documents/{id}/issues?type=&severity=&status=`, `GET /documents/{id}/health`, and `POST /issues/{id}/feedback` with `{"feedback":"confirm"}` or `{"feedback":"false_positive"}`. `audit_runs.tokens_used`, `estimated_cost`, and `stage_timings` record extraction usage and duration.

### Universal LLM Provider & Auto-Detection

The API includes a **universal LLM adapter** supporting any cloud, self-hosted, or local provider without extra SDK dependencies. If `LLM_PROVIDER` is left at default or unset, the system **auto-detects** your provider based on existing environment variables:

| Provider | Environment Variable(s) | Default Model | API Endpoint | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **OpenAI** | `OPENAI_API_KEY` or `LLM_API_KEY` | `gpt-4o-mini` | `https://api.openai.com/v1` | Standard OpenAI API |
| **Anthropic (Claude)** | `ANTHROPIC_API_KEY` | `claude-3-5-haiku-20241022` | `https://api.anthropic.com/v1/messages` | Native Messages API with `x-api-key` |
| **Google Gemini** | `GEMINI_API_KEY` or `GOOGLE_API_KEY` | `gemini-1.5-flash` | `https://generativelanguage.googleapis.com/v1beta/openai` | Google's OpenAI-compatible endpoint |
| **Groq** | `GROQ_API_KEY` | `qwen/qwen3.8-27b` | `https://api.groq.com/openai/v1` | OpenAI-compatible Groq endpoint |
| **OpenRouter** | `OPENROUTER_API_KEY` | `openai/gpt-4o-mini` | `https://openrouter.ai/api/v1` | Aggregator for 100+ models |
| **Ollama (Local)** | `OLLAMA_HOST` or `LLM_PROVIDER=ollama` | `llama3.2` | `http://localhost:11434/v1` | **No API key required!** |
| **vLLM / Local / LMStudio** | `LLM_PROVIDER=local` | `local-model` | `http://localhost:8000/v1` | **No API key required!** |
| **DeepSeek** | `DEEPSEEK_API_KEY` | `deepseek-chat` | `https://api.deepseek.com/v1` | OpenAI-compatible DeepSeek endpoint |
| **Azure OpenAI** | `AZURE_OPENAI_API_KEY` + `LLM_API_BASE` | `gpt-4o-mini` | Custom Azure URL | Authenticates with `api-key` header |
| **Fake / Test Client** | `LLM_PROVIDER=fake` | `fake-model` | N/A | **Zero cost & zero credentials** for CI/tests |

#### JSON Parsing & Compatibility
- **Markdown & Conversational Stripper (`extract_json_payload`)**: Extracts valid JSON whether output as pure JSON, fenced in ```` ```json ... ``` ````, or surrounded by conversational introductory/trailing text.
- **`response_format` 400 Fallback**: If a local engine (e.g. older Ollama or custom vLLM proxy) rejects `response_format: {"type": "json_object"}` with HTTP 400, the client automatically disables the flag and retries.

### Deterministic Verification Engine

The deterministic checks handle multi-section tables and layout metadata:

1. **Decoupled Bounding Boxes & Token Reduction**:
   - Table prompts strip raw `[x0, y0, x1, y1]` float coordinates from the LLM prompt payload, reducing table prompt tokens by **31.4%** across the 6 detected tables in the evaluation corpus (2,645 to 1,815 tokens using `ceil(len(prompt) / 4)`, measured by [`eval/bench_tokens.py`](eval/bench_tokens.py)).
   - Precise bounding boxes remain stored in `TextChunk.table_cells` in the database and are resolved post-hoc by matching `(table_row, table_col)` during issue generation.
2. **Contiguous-Block Columnar Summation (`sum_mismatch.py`)**:
   - Evaluates tables column-by-column across vertically sorted rows, grouping only contiguous items preceding each subtotal or total row.
   - Intermediate subtotals (*Total Current Assets*, *Total Non-Current Assets*, *Total Assets*) verify against their own sections and reset the accumulator, preventing subtotal double-counting across adjacent sections.
   - Header years (e.g., `2024`) and non-numeric labels are automatically suppressed from component parts.
   - Incorporates relative tolerance (`max(0.01, total * 0.005)`) to handle standard accounting rounding in financial statements.
3. **Row-Aligned Percentage Mismatch Detection (`percent_mismatch.py`)**:
   - When facts originate from tables with row indices, base, current, and percentage claims are strictly scoped to the same table row, preventing cross-row metric collisions.
4. **Multi-Line Header & Borderless Detection (`pdf_parser.py`)**:
   - Inspects rows 0 and 1 for section/date labels to detect multi-line headers and sets `header_row = 1` so date rows are not treated as data rows.
   - Includes a `lines_strict` fallback strategy in `page.find_tables()` for lightly ruled tables.

The [planted-error fixture](samples/phase2_planted_errors.pdf) includes a conflicting revenue claim, incorrect table total, incorrect percentage, reversed dates, two semantic contradictions, and two semantic near-miss decoys. Its [expected issues](samples/phase2_expected_issues.json) are reused in the Phase 4 evaluation corpus. Regenerate it with `python3 samples/create_phase2_fixture.py`.

## Testing & CI (GitHub Actions Tester)

The project includes unit test coverage and an automated GitHub Actions CI workflow:

### Local Test Execution

Run the standalone unit test suite across checks, normalization, candidate selection, and universal LLM providers:

```bash
python3 -m pytest api/tests/test_checks api/tests/test_value_normalization.py api/tests/test_semantic_candidates.py api/tests/test_llm.py -v
```

### GitHub Actions CI Workflow (`.github/workflows/ci.yml`)

Every push and pull request triggers automated CI:
- **`test-api`**: Sets up Python 3.12, installs API dependencies, runs `ruff check .` for linting, and executes the Pytest suite with `LLM_PROVIDER=fake` (zero cost and zero API credentials required).
- **`test-web`**: Sets up Node.js 20, verifies npm dependencies, and runs `npm run build` to validate the frontend.

## Phase 3: semantic contradiction detection

Apply the semantic cache migration after configuring the database:

```bash
make migrate-local
```

The audit now adds a `semantic` stage. It retrieves each claim's nearest sentence neighbors with pgvector cosine distance, filters weak/nearby pairs and pairs already checked by deterministic rules, ranks the remaining pairs, and caps the set. Defaults are top 5 neighbors, similarity 0.70, 12 chunks of same-page separation, 50 pairs per audit, and 0.75 confidence. Override them with the `SEMANTIC_*` settings in `.env`.

Use the sample runner to verify the pipeline and see timings, facts, issues, token usage, cost, and issue names:

```bash
make audit-sample ARGS=--fake-llm
```

The fake client returns deterministic fixture facts and judgments, so this command does not need an LLM API key. It still needs the local database, applied migrations, API dependencies, and the FastEmbed model available. For real provider verification, configure `LLM_API_KEY`, `LLM_MODEL`, and the input/output USD-per-million prices, then run `make audit-sample` without the flag. The configured `LLM_MAX_COST_PER_AUDIT_USD` is checked before every call using a conservative input-byte ceiling and the configured maximum output tokens. Cached pair verdicts are keyed by normalized pair text and do not spend tokens again.

Semantic issues are labeled “AI-judged,” show confidence and any review flag, and display both evidence quotes with the reported spans marked. Selecting one highlights all cited pages and links the locations. The issue endpoint also accepts a `detector` filter alongside type, severity, and status.

## Architecture

```mermaid
flowchart LR
  Web[Next.js viewer] --> API[FastAPI routers]
  API --> Services[Services]
  Services --> Repos[Repositories]
  Repos --> DB[(PostgreSQL + pgvector)]
  API --> Files[(PDF upload volume)]
```

## Data and design decisions

- Document lifecycle state is derived from the latest `audit_runs` row. Progress and stage state live on that run so each retry is independently observable.
- Uploaded source files live in the Docker `uploads` volume; document rows retain their `storage_path`.
- Chunk and evidence `bboxes` are JSONB arrays of normalized `[x0, y0, x1, y1]` coordinates in the range 0–1, with top-left origin. Each rectangle describes one sentence/word region in the corresponding page coordinate system.
- Embedding vector size is read from `EMBEDDING_DIM` and defaults to 384 for the local FastEmbed bge-small model. The chunks table uses an HNSW cosine-distance index for candidate retrieval.
- Each issue has a detector name and a fingerprint unique within its audit run, making issue writes idempotent on retry.
- Table cells store row/column indices, text, and normalized bounding boxes; table-level bounds are retained too. Sentence extraction excludes words inside detected tables.
- The health score starts at 100 and subtracts 15 per open high issue, 7 per medium issue, and 3 per low issue, clamped at zero. Confirmed and false-positive issues do not reduce the score.

## Evaluation

The Phase 4 evaluation harness ([`eval/run_eval.py`](eval/run_eval.py)) runs the full parsing, embedding, fact-normalization, deterministic check, and semantic candidate/judging pipeline against a 10-PDF corpus in `eval/corpus/` and writes [`eval/RESULTS.md`](eval/RESULTS.md) and [`eval/results.json`](eval/results.json).

### Corpus

- **10 PDFs (3 clean, 7 with planted issues)** generated by [`eval/generate_corpus.py`](eval/generate_corpus.py), reusing [`samples/phase2_planted_errors.pdf`](samples/phase2_planted_errors.pdf).
- Covers all 5 issue types (`same_metric_conflict`, `sum_mismatch`, `percent_mismatch`, `date_order`, `semantic_contradiction`), multi-subtotal tables, cross-page conflicts, near-miss decoys (different periods, scale-equivalent `$2.5M` vs `$2,500,000`, 0.5% rounding tolerance, non-contradictory policy exceptions), and unruled/short edge cases.

### Reproduce

```bash
make eval                        # Deterministic CI mode using FakeLLMClient (0 API cost)
make eval-real                   # Uses the LLM provider configured in .env
python3 eval/bench_tokens.py     # Measures table prompt token reduction with/without bboxes
```

### Results (`make eval`, `fake_llm` mode)

Deterministic checks and the semantic detector (`llm_pair`) are reported separately. In `fake_llm` mode, a deterministic stub supplies extracted facts and pair verdicts so CI verifies extraction wiring, normalization, deterministic rules, and FastEmbed candidate selection (`0.60s` total across 10 PDFs, `0` API tokens/cost); run `make eval-real` to evaluate real LLM extraction and judging.

| Group | TP | FP | FN | Precision | Recall | F1 | FP / Clean Doc | Tokens | Cost (USD) | Time (s) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic (all 4 checks) | 11 | 0 | 1 | 1.000 | 0.917 | 0.957 | 0.000 | 0 | $0.0000 | 0.60 |
| Semantic (`llm_pair`) | 3 | 0 | 2 | 1.000 | 0.600 | 0.750 | 0.000 | 0 | $0.0000 | 0.60 |
| **Overall (combined)** | 14 | 0 | 3 | 1.000 | 0.824 | 0.903 | 0.000 | 0 | $0.0000 | 0.60 |

| Detector | Issue Type | TP | FP | FN | Precision | Recall | F1 | FP / Clean Doc |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Deterministic | `same_metric_conflict` | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| Deterministic | `sum_mismatch` | 2 | 0 | 1 | 1.000 | 0.667 | 0.800 | 0.000 |
| Deterministic | `percent_mismatch` | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| Deterministic | `date_order` | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 0.000 |
| Semantic (`llm_pair`) | `semantic_contradiction` | 3 | 0 | 2 | 1.000 | 0.600 | 0.750 | 0.000 |

### Known limitations

1. **Unruled / borderless tables**: `pdf_parser.py` relies on PyMuPDF's `find_tables()` (`lines_strict` fallback). Unruled tables (`07_borderless_and_edge_cases.pdf` p1) are parsed as plain text rather than `table` chunks, so `sum_mismatch` misses them (`0.667` recall).
2. **Cosine similarity cutoff drops antonym contradictions**: Candidate retrieval filters out pairs with cosine similarity below `0.70` (`SEMANTIC_SIMILARITY_THRESHOLD`). In `06_policy_contradictions.pdf`, `"strictly prohibited from"` vs `"may freely"` scored `0.669` with `BAAI/bge-small-en-v1.5` and was dropped before judging.
3. **Short or same-page semantic claims**: `is_claim_like()` skips sentences shorter than 55 characters or 8 words, and `generate_candidate_pairs()` skips same-page pairs closer than 12 chunks (`SEMANTIC_MIN_CHUNK_DISTANCE`), missing short same-page contradictions (`07_borderless_and_edge_cases.pdf` p1).
4. **Newline sentence splits in `pysbd`**: `pdf_parser.py` joins blocks and pages with `\n\n`, which `pysbd` treats as sentence boundaries (causing 2 existing failures in `api/tests/test_pdf_parser.py`).
5. **`fake_llm` evaluation scope**: `make eval` measures deterministic rules and embedding retrieval against a deterministic stub rather than a live LLM; real LLM extraction errors and judge false positives require `make eval-real`.
