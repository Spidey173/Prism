# Architecture & Audit Pipeline

## Components

- **Web (`web/`)**: Next.js 15 App Router workspace (`AuditWorkspace`) that uploads PDFs, polls run status every 1s (with retry on transient errors) until `done`/`completed`/`failed`, lazy-renders PDF pages via `pdfjs-dist` + `IntersectionObserver`, highlights only the active page and selected chunk/issue bounding boxes, surfaces incomplete-audit warnings, and virtualizes the chunk debug list.
- **API (`api/app/`)**: FastAPI application exposing `/health`, `/health/db`, document upload/status/annotations/file routes, and issue/health/feedback routes (full schema at `http://localhost:8000/docs`).
- **Database (`PostgreSQL 17 + pgvector`)**: Stores `documents`, `audit_runs`, `pages`, `chunks` (with 384-dim `Vector` + HNSW cosine index), `facts`, `issues`, `issue_evidence`, `issue_feedback`, and `semantic_verdict_cache`.

## Audit Pipeline Stages

1. **Parsing (`parsing`)**: `pdf_parser.py` extracts tables (`PyMuPDF` `find_tables()` with `lines_strict` fallback) and sentences (`pysbd`), storing normalized `[x0, y0, x1, y1]` coordinates (`0–1`, top-left origin). PDFs with no text layer raise `ScannedPdfError`.
2. **Embedding (`embedding`)**: `document_service.py` embeds unique claim-like sentences locally using a lazy singleton `FastEmbed` (`BAAI/bge-small-en-v1.5`, length-sorted `batch_size=64`, `max_length=128`) and bulk-inserts `TextChunk` rows (nullable `embedding` for non-claim/table/header/duplicate chunks).
3. **Fact Extraction (`extracting`)**: `fact_extraction.py` packs numeric/date sentences and tables into token-budgeted batches, runs bounded concurrent calls (`LLM_EXTRACTION_CONCURRENCY`, compact JSON, thinking disabled when supported) through `BudgetedLLMClient`, and normalizes values (`value_normalization.py`).
4. **Deterministic Checks (`checking`)**: `services/checks/` runs 4 pure-Python rules: `same_metric_conflict`, `sum_mismatch`, `percent_mismatch`, and `date_order`.
5. **Semantic Review (`semantic`)**: `semantic_audit.py` retrieves top-k cosine neighbors from `pgvector`, filters deterministic/nearby/weak pairs, checks `semantic_verdict_cache`, and judges remaining pairs with the LLM.

## Known Limitations

1. **Unruled tables**: Completely borderless tables are parsed as plain sentence chunks rather than `table` chunks.
2. **Short/antonym semantic claims**: `is_claim_like()` skips short sentences (`< 25` chars) and non-claim prose, and `SEMANTIC_SIMILARITY_THRESHOLD` (`0.70`) can filter out direct antonym pairs.
3. **Newline boundaries in `pysbd`**: `pdf_parser.py` joins blocks and pages with `\n\n`, which `pysbd` treats as sentence boundaries.
