from __future__ import annotations

import asyncio
import hashlib
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

import structlog
from fastapi import HTTPException, UploadFile, status
from sqlalchemy import delete, func, insert, inspect, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.session import SessionLocal, engine
from app.models.audit import AuditRun, Document, Page, TextChunk
from app.repositories.documents import (
    chunks_for_page,
    find_by_hash,
    get_document,
    get_page,
    latest_run,
)
from app.schemas.documents import AuditStatus, ChunkAnnotation, DocumentCreated, PageAnnotations
from app.services.llm import LLMClient
from app.services.pdf_parser import ScannedPdfError, parse_pdf
from app.services.semantic_candidates import select_claim_segment_indices

logger = structlog.get_logger(__name__)

_EMBED_LOCK = threading.Lock()
_EMBED_MODELS: dict[tuple[str, int], Any] = {}
_AUDIT_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="prism-audit")


def _get_embedding_model(model_name: str, max_length: int = 128) -> Any:
    key = (model_name, max_length)
    model = _EMBED_MODELS.get(key)
    if model is not None:
        return model
    with _EMBED_LOCK:
        model = _EMBED_MODELS.get(key)
        if model is not None:
            return model
        from fastembed import TextEmbedding

        threads = min(4, os.cpu_count() or 2)
        try:
            model = TextEmbedding(model_name=model_name, threads=threads, local_files_only=True)
        except Exception:
            model = TextEmbedding(model_name=model_name, threads=threads)
        tokenizer = getattr(getattr(model, "model", None), "tokenizer", None)
        if tokenizer is not None:
            truncation = tokenizer.truncation or {}
            tokenizer.enable_truncation(
                max_length=max_length,
                direction=truncation.get("direction", "right"),
            )
        _EMBED_MODELS[key] = model
        return model


async def process_document_off_loop(
    document_id: uuid.UUID,
    audit_run_id: uuid.UUID | None = None,
) -> None:
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(
        _AUDIT_EXECUTOR,
        partial(process_document, document_id, audit_run_id=audit_run_id),
    )


def _response_for_existing(db: Session, document: Document, data: bytes) -> DocumentCreated:
    run = latest_run(db, document.id)
    if run is None or (run.status or "").lower() == "failed":
        stored_path = Path(document.storage_path)
        if not stored_path.is_file():
            stored_path.parent.mkdir(parents=True, exist_ok=True)
            stored_path.write_bytes(data)
        new_run = AuditRun(id=uuid.uuid4(), document_id=document.id, status="queued", stage="parsing", progress=0)
        db.add(new_run)
        db.commit()
        db.refresh(new_run)
        return DocumentCreated(
            id=document.id,
            audit_run_id=new_run.id,
            deduplicated=False,
            status=new_run.status,
            error=None,
        )
    return DocumentCreated(
        id=document.id,
        audit_run_id=run.id,
        deduplicated=True,
        status=run.status,
        error=run.error,
    )


def create_upload(db: Session, upload: UploadFile, data: bytes) -> DocumentCreated:
    settings = get_settings()
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"PDF exceeds the {settings.max_upload_bytes}-byte upload limit.",
        )
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="Upload must be a PDF beginning with %PDF-.")

    content_hash = hashlib.sha256(data).hexdigest()
    existing = find_by_hash(db, content_hash)
    if existing is not None:
        return _response_for_existing(db, existing, data)

    upload_dir = Path(settings.upload_dir).expanduser().resolve()
    upload_dir.mkdir(parents=True, exist_ok=True)
    document_id = uuid.uuid4()
    stored_path = upload_dir / f"{document_id}.pdf"
    temporary_path = stored_path.with_suffix(".pdf.tmp")
    temporary_path.write_bytes(data)
    temporary_path.replace(stored_path)

    document = Document(
        id=document_id,
        filename=(upload.filename or "document.pdf")[:512],
        content_hash=content_hash,
        storage_path=str(stored_path),
    )
    run = AuditRun(document_id=document_id, status="queued", stage="parsing", progress=0)
    db.add_all([document, run])
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        stored_path.unlink(missing_ok=True)
        duplicate = find_by_hash(db, content_hash)
        if duplicate is not None:
            return _response_for_existing(db, duplicate, data)
        raise
    db.refresh(run)
    return DocumentCreated(
        id=document.id,
        audit_run_id=run.id,
        deduplicated=False,
        status=run.status,
        error=None,
    )


def process_document(
    document_id: uuid.UUID,
    llm_client: LLMClient | None = None,
    audit_run_id: uuid.UUID | None = None,
) -> None:
    started = time.perf_counter()
    db = SessionLocal()
    run: AuditRun | None = None
    try:
        document = get_document(db, document_id)
        run = db.get(AuditRun, audit_run_id) if audit_run_id is not None else latest_run(db, document_id)
        if document is None or run is None:
            return
        if run.status in {"done", "failed"}:
            return

        run.status = "running"
        run.stage = "parsing"
        run.progress = 5
        run.skipped_calls = 0
        run.started_at = run.started_at or datetime.now(UTC)
        run.stage_timings = {}
        db.commit()

        settings = get_settings()
        stage_timings: dict[str, Any] = {}
        stage_started = time.perf_counter()
        pdf_bytes = Path(document.storage_path).read_bytes()
        parsed = parse_pdf(pdf_bytes, max_pages=settings.max_pdf_pages)
        db.execute(delete(TextChunk).where(TextChunk.document_id == document_id))
        db.execute(delete(Page).where(Page.document_id == document_id))
        page_models = [
            Page(
                document_id=document_id,
                page_number=page.page_number,
                width=page.width,
                height=page.height,
                text=page.text,
            )
            for page in parsed.pages
        ]
        db.add_all(page_models)
        db.flush()
        page_ids = {page.page_number: page.id for page in page_models}
        parsing_seconds = round(time.perf_counter() - stage_started, 3)
        stage_timings["parsing_seconds"] = parsing_seconds
        logger.info(
            "audit_stage_completed",
            document_id=str(document_id),
            audit_run_id=str(run.id),
            stage="parsing",
            duration_seconds=parsing_seconds,
            pages=len(parsed.pages),
            segments=len(parsed.segments),
        )

        stage_started = time.perf_counter()
        selected_indices, sentences_found = select_claim_segment_indices(parsed.segments)
        embedding_total = len(selected_indices)
        run.stage = "embedding"
        run.progress = 35 if embedding_total > 0 else 54
        stage_timings["sentences_found"] = sentences_found
        stage_timings["embedding_total"] = embedding_total
        stage_timings["sentences_embedded"] = 0
        run.stage_timings = {**run.stage_timings, **stage_timings}
        db.commit()

        embed_started = time.perf_counter()
        embeddings_by_idx: dict[int, list[float]] = {}
        if selected_indices:
            model = _get_embedding_model(settings.embedding_model, max_length=128)
            order = sorted(selected_indices, key=lambda index: len(parsed.segments[index].text))
            sorted_texts = [parsed.segments[index].text for index in order]
            last_reported = 0
            for pos, embedding in enumerate(model.embed(sorted_texts, batch_size=64), start=1):
                original_index = order[pos - 1]
                embeddings_by_idx[original_index] = (
                    embedding.tolist() if hasattr(embedding, "tolist") else [float(value) for value in embedding]
                )
                if embedding_total > 64 and pos < embedding_total and pos - last_reported >= 64:
                    last_reported = pos
                    run.progress = 35 + int(19 * pos / embedding_total)
                    stage_timings["sentences_embedded"] = pos
                    run.stage_timings = {**run.stage_timings, **stage_timings}
                    db.commit()
        embed_seconds = round(time.perf_counter() - embed_started, 3)
        sentences_embedded = len(embeddings_by_idx)

        chunk_counts: dict[int, int] = {}
        chunk_rows: list[dict[str, Any]] = []
        for index, segment in enumerate(parsed.segments):
            page_index = chunk_counts.get(segment.page_number, 0)
            chunk_counts[segment.page_number] = page_index + 1
            chunk_rows.append(
                {
                    "id": uuid.uuid4(),
                    "document_id": document_id,
                    "page_id": page_ids[segment.page_number],
                    "chunk_index": page_index,
                    "sentence_id": segment.sentence_id,
                    "segment_index": segment.segment_index,
                    "chunk_type": segment.chunk_type,
                    "text": segment.text,
                    "bboxes": segment.bboxes,
                    "table_cells": segment.table_cells,
                    "table_bbox": segment.table_bbox,
                    "header_row": segment.header_row,
                    "embedding": embeddings_by_idx.get(index),
                }
            )
        insert_started = time.perf_counter()
        if chunk_rows:
            db.execute(insert(TextChunk), chunk_rows)
        db.commit()
        insert_seconds = round(time.perf_counter() - insert_started, 3)

        embedding_seconds = round(time.perf_counter() - stage_started, 3)
        stage_timings["sentences_embedded"] = sentences_embedded
        stage_timings["embed_seconds"] = embed_seconds
        stage_timings["insert_seconds"] = insert_seconds
        stage_timings["embedding_seconds"] = embedding_seconds
        stage_timings["ingestion_seconds"] = round(parsing_seconds + embedding_seconds, 3)
        run.stage = "extracting"
        run.progress = 55
        run.stage_timings = {**run.stage_timings, **stage_timings}
        db.commit()
        logger.info(
            "audit_stage_completed",
            document_id=str(document_id),
            audit_run_id=str(run.id),
            stage="embedding",
            duration_seconds=embedding_seconds,
            sentences_found=sentences_found,
            sentences_embedded=sentences_embedded,
            embed_seconds=embed_seconds,
            insert_seconds=insert_seconds,
            chunks=len(chunk_rows),
        )

        stage_started = time.perf_counter()
        from app.services.fact_extraction import extract_facts
        from app.services.llm import OutputTokenRateLimiter

        rate_limiter = (
            OutputTokenRateLimiter(settings.llm_max_output_tokens_per_min)
            if settings.llm_max_output_tokens_per_min and settings.llm_max_output_tokens_per_min > 0
            else None
        )
        shared_client = None
        if llm_client is not None:
            from app.services.fact_extraction import budgeted_client

            shared_client = budgeted_client(db, run, settings, llm_client, rate_limiter=rate_limiter)
        extract_facts(db, run, document_id, settings, llm_client=shared_client, rate_limiter=rate_limiter)
        fact_extraction_seconds = round(time.perf_counter() - stage_started, 3)
        stage_timings["fact_extraction_seconds"] = fact_extraction_seconds
        run.stage_timings = {**run.stage_timings, **stage_timings}
        logger.info(
            "audit_stage_completed",
            document_id=str(document_id),
            audit_run_id=str(run.id),
            stage="extracting",
            duration_seconds=fact_extraction_seconds,
        )

        stage_started = time.perf_counter()
        run.stage = "checking"
        run.progress = 82
        db.commit()
        from app.services.checks.runner import run_deterministic_checks

        run_deterministic_checks(db, run, document_id)
        deterministic_checks_seconds = round(time.perf_counter() - stage_started, 3)
        stage_timings["deterministic_checks_seconds"] = deterministic_checks_seconds
        run.stage = "semantic"
        run.progress = 92
        run.stage_timings = {**run.stage_timings, **stage_timings}
        db.commit()
        logger.info(
            "audit_stage_completed",
            document_id=str(document_id),
            audit_run_id=str(run.id),
            stage="checking",
            duration_seconds=deterministic_checks_seconds,
        )

        stage_started = time.perf_counter()
        from app.services.semantic_audit import run_semantic_audit

        run_semantic_audit(db, run, document_id, settings, llm_client=shared_client, rate_limiter=rate_limiter)
        semantic_check_seconds = round(time.perf_counter() - stage_started, 3)
        stage_timings["semantic_check_seconds"] = semantic_check_seconds
        logger.info(
            "audit_stage_completed",
            document_id=str(document_id),
            audit_run_id=str(run.id),
            stage="semantic",
            duration_seconds=semantic_check_seconds,
        )

        run.stage = "done"
        run.progress = 100
        run.status = "done"
        run.finished_at = datetime.now(UTC)
        run.stage_timings = {**run.stage_timings, **stage_timings}
        db.commit()
        stage_keys = (
            "parsing_seconds",
            "embedding_seconds",
            "fact_extraction_seconds",
            "deterministic_checks_seconds",
            "semantic_check_seconds",
        )
        slowest_stage = max(stage_keys, key=lambda key: float(stage_timings.get(key, 0.0)))
        logger.info(
            "document_audit_completed",
            document_id=str(document_id),
            audit_run_id=str(run.id),
            chunks=len(chunk_rows),
            total_seconds=round(time.perf_counter() - started, 3),
            slowest_stage=slowest_stage,
            timings=stage_timings,
        )
    except ScannedPdfError as exc:
        _mark_failed(db, document_id, str(exc), run_id=run.id if run is not None else None)
    except Exception as exc:
        logger.exception("document_ingestion_failed", document_id=str(document_id))
        _mark_failed(db, document_id, str(exc), run_id=run.id if run is not None else None)
    finally:
        db.close()


def _mark_failed(db: Session, document_id: uuid.UUID, reason: str, run_id: uuid.UUID | None = None) -> None:
    db.rollback()
    run = db.get(AuditRun, run_id) if run_id is not None else latest_run(db, document_id)
    if run is None:
        return
    run.status = "failed"
    run.stage = "failed"
    run.error = reason[:4000]
    run.finished_at = datetime.now(UTC)
    db.commit()


def mark_interrupted_runs_failed() -> None:
    if not inspect(engine).has_table("audit_runs"):
        logger.warning("skipping_startup_run_cleanup_no_table")
        return
    with SessionLocal() as db:
        db.execute(
            update(AuditRun)
            .where(AuditRun.status.in_(["running", "queued"]))
            .values(
                status="failed",
                stage="failed",
                error="Processing was interrupted by an API restart before completion.",
                finished_at=func.now(),
            )
        )
        db.commit()


def summarize_run_completeness(run: AuditRun | None) -> tuple[bool, list[str]]:
    """Return (incomplete, reasons) for an audit run."""
    if run is None:
        return False, []
    timings = getattr(run, "stage_timings", None) or {}

    reasons: list[str] = []
    ext_skipped = timings.get("extraction_calls_skipped")
    ext_total = timings.get("extraction_batches_total") or timings.get("extraction_calls")
    if isinstance(ext_skipped, int) and ext_skipped > 0:
        if isinstance(ext_total, int) and ext_total > 0:
            reasons.append(
                f"Numeric & date fact extraction skipped {ext_skipped} of {ext_total} batches; rule checks ran on partial facts."
            )
        else:
            reasons.append(f"Numeric & date fact extraction skipped {ext_skipped} batch(es); rule checks ran on partial facts.")

    sem_skipped = timings.get("semantic_batches_skipped")
    sem_total = timings.get("semantic_batches_total")
    if isinstance(sem_skipped, int) and sem_skipped > 0:
        if isinstance(sem_total, int) and sem_total > 0:
            reasons.append(f"Semantic contradiction review skipped {sem_skipped} of {sem_total} batches.")
        else:
            reasons.append(f"Semantic contradiction review skipped {sem_skipped} batch(es).")

    ext_budget = bool(timings.get("extraction_stopped_by_budget"))
    sem_budget = bool(timings.get("semantic_stopped_by_budget"))
    if ext_budget:
        reasons.append("Numeric & date fact extraction stopped early because the audit cost limit was reached.")
    if sem_budget:
        reasons.append("Semantic contradiction review stopped early because the audit cost limit was reached.")
    if timings.get("llm_cost_limit_reached") and not (ext_budget or sem_budget):
        reasons.append("AI checks stopped early because the audit cost limit was reached.")

    skipped_calls = getattr(run, "skipped_calls", 0) or 0
    if skipped_calls > 0 and not reasons:
        reasons.append(
            f"{skipped_calls} AI check batch(es) failed or were skipped (extraction and/or semantic review); unverified issues may remain."
        )

    incomplete = bool(reasons) or skipped_calls > 0 or bool(timings.get("llm_cost_limit_reached"))
    return incomplete, reasons


def read_status(db: Session, document_id: uuid.UUID) -> AuditStatus:
    document = get_document(db, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    run = latest_run(db, document_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Audit run not found.")
    timings = run.stage_timings or {}
    sentences_found = timings.get("sentences_found")
    sentences_embedded = timings.get("sentences_embedded")
    embedding_total = timings.get("embedding_total")
    embedding_progress: int | None = None
    if isinstance(embedding_total, int):
        if embedding_total == 0:
            embedding_progress = 100 if run.stage != "parsing" else 0
        elif isinstance(sentences_embedded, int):
            embedding_progress = min(100, int(100 * sentences_embedded / embedding_total))
    extraction_batches_done = timings.get("extraction_batches_done")
    extraction_batches_total = timings.get("extraction_batches_total")
    progress_message: str | None = None
    if run.stage == "extracting" and isinstance(extraction_batches_total, int):
        done = extraction_batches_done if isinstance(extraction_batches_done, int) else 0
        progress_message = f"extracted {done}/{extraction_batches_total} batches"
    elif run.stage == "embedding" and isinstance(embedding_total, int):
        done = sentences_embedded if isinstance(sentences_embedded, int) else 0
        progress_message = f"embedded {done}/{embedding_total} claims"
    incomplete, incomplete_reasons = summarize_run_completeness(run)
    return AuditStatus(
        document_id=document_id,
        audit_run_id=run.id,
        status=run.status,
        stage=run.stage,
        progress=run.progress,
        skipped_calls=run.skipped_calls,
        incomplete=incomplete,
        incomplete_reasons=incomplete_reasons,
        error=run.error,
        sentences_found=sentences_found if isinstance(sentences_found, int) else None,
        sentences_embedded=sentences_embedded if isinstance(sentences_embedded, int) else None,
        embedding_total=embedding_total if isinstance(embedding_total, int) else None,
        embedding_progress=embedding_progress,
        extraction_batches_done=extraction_batches_done if isinstance(extraction_batches_done, int) else None,
        extraction_batches_total=extraction_batches_total if isinstance(extraction_batches_total, int) else None,
        progress_message=progress_message,
    )


def read_page_annotations(db: Session, document_id: uuid.UUID, page_number: int) -> PageAnnotations:
    page = get_page(db, document_id, page_number)
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found or document is not parsed yet.")
    chunks = chunks_for_page(db, page.id)
    payload = PageAnnotations(
        document_id=document_id,
        page_number=page.page_number,
        width=page.width,
        height=page.height,
        chunks=[
            ChunkAnnotation(
                id=chunk.id,
                sentence_id=chunk.sentence_id,
                segment_index=chunk.segment_index,
                page_number=page.page_number,
                text=chunk.text,
                bboxes=chunk.bboxes,
                chunk_type=chunk.chunk_type,
                table_cells=chunk.table_cells,
                table_bbox=chunk.table_bbox,
                header_row=chunk.header_row,
            )
            for chunk in chunks
        ],
    )
    response_bytes = len(payload.model_dump_json().encode("utf-8"))
    logger.info(
        "page_annotations_served",
        document_id=str(document_id),
        page_number=page_number,
        chunks=len(payload.chunks),
        response_bytes=response_bytes,
    )
    return payload


def document_file_path(db: Session, document_id: uuid.UUID) -> tuple[Path, str]:
    document = get_document(db, document_id)
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    path = Path(document.storage_path)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Stored PDF file is missing.")
    return path, document.filename
