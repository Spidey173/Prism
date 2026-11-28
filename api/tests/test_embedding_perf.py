from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

import pytest
from fastapi import BackgroundTasks, Response

from app.core.config import Settings
from app.routers.documents import upload_document
from app.schemas.documents import AuditStatus, DocumentCreated
from app.services import document_service
from app.services.pdf_parser import ParsedDocument, ParsedPage, ParsedSegment
from app.services.semantic_candidates import is_claim_like, select_claim_segment_indices


def test_claim_filter_and_dedup_and_repeated_headers() -> None:
    segments = [
        # Repeated header on 3 pages -> excluded
        ParsedSegment(uuid4(), 0, 1, "DailyDrop Notes - 2025 Comprehensive Guide", [[0.0, 0.0, 1.0, 0.1]]),
        ParsedSegment(uuid4(), 0, 2, "DailyDrop Notes - 2025 Comprehensive Guide", [[0.0, 0.0, 1.0, 0.1]]),
        ParsedSegment(uuid4(), 0, 3, "DailyDrop Notes - 2025 Comprehensive Guide", [[0.0, 0.0, 1.0, 0.1]]),
        # Too short (<25 chars) -> excluded
        ParsedSegment(uuid4(), 0, 1, "Revenue is $10M.", [[0.0, 0.2, 0.4, 0.3]]),
        # Non-claim sentence (no digit/percent/date/comparison word) -> excluded
        ParsedSegment(uuid4(), 0, 1, "Welcome to the architectural overview section.", [[0.0, 0.3, 0.8, 0.4]]),
        # Claim-like sentence -> included once
        ParsedSegment(uuid4(), 0, 1, "Acme reported revenue of $1.5M in FY2025.", [[0.0, 0.4, 0.8, 0.5]]),
        # Duplicate normalized text on page 2 -> deduped
        ParsedSegment(uuid4(), 0, 2, "  acme   reported revenue of $1.5M in FY2025. ", [[0.0, 0.4, 0.8, 0.5]]),
        # Table chunk -> excluded from sentence embedding
        ParsedSegment(uuid4(), 0, 1, "North | 40\nTotal | 100", [[0.0, 0.6, 0.8, 0.9]], chunk_type="table"),
    ]

    assert not is_claim_like("Revenue is $10M.")
    assert not is_claim_like("Welcome to the architectural overview section.")
    assert is_claim_like("Acme reported revenue of $1.5M in FY2025.")
    assert is_claim_like("The service agreement cannot be renewed after the initial term.")

    selected, sentences_found = select_claim_segment_indices(segments)
    assert sentences_found == 7
    assert selected == [5]


def test_embedding_model_config_prefers_embedding_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
    monkeypatch.setenv("EMBEDDING_DIM", "384")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.embedding_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert settings.fastembed_model == "sentence-transformers/all-MiniLM-L6-v2"
    assert settings.embedding_dim == 384


def test_process_document_records_timings_nullable_embeddings_and_early_deterministic(tmp_path: Path) -> None:
    pdf_file = tmp_path / "sample.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n%stub")
    doc_id = uuid4()
    run_id = uuid4()
    doc = SimpleNamespace(id=doc_id, storage_path=str(pdf_file))
    run = SimpleNamespace(
        id=run_id,
        document_id=doc_id,
        status="queued",
        stage="parsing",
        progress=0,
        skipped_calls=0,
        started_at=None,
        finished_at=None,
        stage_timings={},
        error=None,
    )
    parsed = ParsedDocument(
        pages=[ParsedPage(page_number=1, width=612.0, height=792.0, text="p1")],
        segments=[
            ParsedSegment(uuid4(), 0, 1, "Welcome to the architectural overview section.", [[0.1, 0.1, 0.5, 0.2]]),
            ParsedSegment(uuid4(), 0, 1, "Acme reported revenue of $1.5M in FY2025 and later $1.2M.", [[0.1, 0.3, 0.8, 0.4]]),
            ParsedSegment(uuid4(), 0, 1, "Revenue grew by 12.5% year over year.", [[0.1, 0.5, 0.7, 0.6]]),
        ],
    )

    embed_calls: list[tuple[list[str], int]] = []

    class FakeEmbedModel:
        def embed(self, texts: list[str], batch_size: int = 256) -> Iterator[list[float]]:
            embed_calls.append((list(texts), batch_size))
            return iter([[0.1] * 4 for _ in texts])

    inserted_batches: list[list[dict[str, object]]] = []
    stage_order: list[str] = []

    db = MagicMock()
    db.get.return_value = run

    def fake_execute(stmt: Any, params: Any = None) -> MagicMock:
        if params is not None and stmt.__class__.__name__ == "Insert":
            inserted_batches.append(list(params))
        return MagicMock()

    db.execute.side_effect = fake_execute

    def fake_det(_db: Any, active_run: Any, _doc_id: UUID) -> int:
        stage_order.append(f"det:{active_run.stage}")
        return 1

    def fake_sem(_db: Any, active_run: Any, _doc_id: UUID, _settings: Any, **_kwargs: Any) -> int:
        stage_order.append(f"sem:{active_run.stage}")
        return 0

    with (
        patch.object(document_service, "SessionLocal", return_value=db),
        patch.object(document_service, "get_document", return_value=doc),
        patch.object(document_service, "parse_pdf", return_value=parsed),
        patch.object(document_service, "_get_embedding_model", return_value=FakeEmbedModel()),
        patch("app.services.fact_extraction.extract_facts", return_value=0),
        patch("app.services.checks.runner.run_deterministic_checks", side_effect=fake_det),
        patch("app.services.semantic_audit.run_semantic_audit", side_effect=fake_sem),
    ):
        document_service.process_document(doc_id, audit_run_id=run_id)

    assert run.status == "done"
    assert len(embed_calls) == 1
    texts_sent, batch_size = embed_calls[0]
    assert batch_size == 64
    # Sorted by length: 37-char sentence before 57-char sentence
    assert texts_sent == [
        "Revenue grew by 12.5% year over year.",
        "Acme reported revenue of $1.5M in FY2025 and later $1.2M.",
    ]

    # One bulk insert for all 3 chunks; non-claim chunk has embedding=None
    assert len(inserted_batches) == 1
    rows = inserted_batches[0]
    assert len(rows) == 3
    assert rows[0]["embedding"] is None
    assert rows[1]["embedding"] == [0.1] * 4
    assert rows[2]["embedding"] == [0.1] * 4

    assert run.stage_timings["sentences_found"] == 3
    assert run.stage_timings["sentences_embedded"] == 2
    assert "embed_seconds" in run.stage_timings
    assert "insert_seconds" in run.stage_timings
    assert stage_order == ["det:checking", "sem:semantic"]


def test_read_status_exposes_embedding_progress() -> None:
    doc_id = uuid4()
    run = SimpleNamespace(
        id=uuid4(),
        status="running",
        stage="embedding",
        progress=44,
        skipped_calls=0,
        error=None,
        stage_timings={"sentences_found": 200, "embedding_total": 100, "sentences_embedded": 50},
    )
    db = MagicMock()
    with (
        patch.object(document_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(document_service, "latest_run", return_value=run),
    ):
        status_out = document_service.read_status(db, doc_id)

    assert isinstance(status_out, AuditStatus)
    assert status_out.sentences_found == 200
    assert status_out.sentences_embedded == 50
    assert status_out.embedding_total == 100
    assert status_out.embedding_progress == 50


def test_upload_schedules_off_loop_background_task() -> None:
    created = DocumentCreated(id=uuid4(), audit_run_id=uuid4(), deduplicated=False, status="queued")
    bg = BackgroundTasks()
    resp = Response()
    upload = MagicMock()
    upload.file.read.return_value = b"%PDF-1.4\ntest"
    db = MagicMock()

    with patch("app.routers.documents.create_upload", return_value=created):
        out = upload_document(bg, resp, upload, db)

    assert out == created
    assert resp.status_code == 202
    assert len(bg.tasks) == 1

    called: list[tuple[UUID, UUID | None]] = []

    def fake_process(doc_id: UUID, audit_run_id: UUID | None = None) -> None:
        called.append((doc_id, audit_run_id))

    with patch.object(document_service, "process_document", side_effect=fake_process):
        asyncio.run(document_service.process_document_off_loop(created.id, audit_run_id=created.audit_run_id))

    assert called == [(created.id, created.audit_run_id)]
    assert bg.tasks[0].func is document_service.process_document_off_loop
