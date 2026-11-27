from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from app.core.config import Settings
from app.services import document_service, semantic_audit
from app.services.fact_extraction import extract_facts
from app.services.llm import FakeLLMClient
from app.services.semantic_candidates import CandidateClaim, CandidatePair


def test_extract_facts_skips_failed_batch_and_continues() -> None:
    doc_id = uuid4()
    run = SimpleNamespace(id=uuid4(), skipped_calls=0, stage_timings={})
    c1 = SimpleNamespace(id=uuid4(), sentence_id=uuid4(), chunk_type="sentence", text="Revenue was $10M in 2025.", header_row=None, table_cells=[])
    c2 = SimpleNamespace(id=uuid4(), sentence_id=uuid4(), chunk_type="table", text="Region | 40\nTotal | 50", header_row=0, table_cells=[{"row": 0, "col": 0, "text": "Region"}, {"row": 1, "col": 0, "text": "Total"}, {"row": 1, "col": 1, "text": "50"}])

    db = MagicMock()
    db.execute.return_value = [(c1, 1), (c2, 2)]
    fake = FakeLLMClient(
        responses=[
            RuntimeError("HTTP 429 persisted after retries"),
            {"facts": [{"chunk_ref": str(c2.id), "subject": "Total", "metric": "Revenue", "raw_value": "50", "quote": "Total: 50", "table_row": 1, "table_col": 1}]},
        ]
    )

    count = extract_facts(db, run, doc_id, Settings(_env_file=None, llm_provider="fake"), llm_client=fake)  # type: ignore[arg-type]

    assert run.skipped_calls == 1
    assert count == 1
    assert fake.calls == 2


def test_semantic_audit_skips_failed_batch_and_continues(monkeypatch) -> None:
    doc_id = uuid4()
    run = SimpleNamespace(id=uuid4(), skipped_calls=0, stage_timings={})
    p1 = CandidatePair(CandidateClaim(uuid4(), 1, 0, uuid4(), "Claim one is valid."), CandidateClaim(uuid4(), 2, 0, uuid4(), "Claim one is invalid."), 0.9)
    p2 = CandidatePair(CandidateClaim(uuid4(), 3, 0, uuid4(), "Notice must be sent."), CandidateClaim(uuid4(), 4, 0, uuid4(), "No notice is required."), 0.9)
    h2 = semantic_audit.pair_text_hash(p2.left.text, p2.right.text)

    monkeypatch.setattr(semantic_audit, "_BATCH_SIZE", 1)
    monkeypatch.setattr(semantic_audit, "fetch_candidate_pairs", lambda *_args, **_kwargs: [p1, p2])
    monkeypatch.setattr(semantic_audit, "_cache_rows", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(semantic_audit, "_persist_judgment_cache", lambda _db, js: {j.pair_hash: SimpleNamespace(pair_hash=j.pair_hash, verdict=j.verdict, reason=j.reason, confidence=j.confidence, conflicting_span_a=j.conflicting_span_a, conflicting_span_b=j.conflicting_span_b) for j in js})
    monkeypatch.setattr(semantic_audit, "_store_issue", lambda *_args, **_kwargs: True)

    db = MagicMock()
    fake = FakeLLMClient(
        responses=[
            RuntimeError("HTTP 503 persisted"),
            {"judgments": [{"pair_hash": h2, "verdict": "contradiction", "reason": "Opposite notice rules.", "confidence": 0.95}]},
        ]
    )

    created = semantic_audit.run_semantic_audit(db, run, doc_id, Settings(_env_file=None, llm_provider="fake"), llm_client=fake)  # type: ignore[arg-type]

    assert run.skipped_calls == 1
    assert created == 1
    assert fake.calls == 2


def test_reupload_after_failed_run_starts_new_run(tmp_path: Path) -> None:
    pdf_file = tmp_path / "doc.pdf"
    pdf_bytes = b"%PDF-1.4\n%test"
    pdf_file.write_bytes(pdf_bytes)
    existing = SimpleNamespace(id=uuid4(), storage_path=str(pdf_file))
    failed_run = SimpleNamespace(id=uuid4(), status="failed", error="HTTP 429")
    db = MagicMock()
    upload = MagicMock(filename="doc.pdf")

    with (
        patch.object(document_service, "find_by_hash", return_value=existing),
        patch.object(document_service, "latest_run", return_value=failed_run),
    ):
        result = document_service.create_upload(db, upload, pdf_bytes)

    assert result.deduplicated is False
    assert result.status == "queued"
    assert result.error is None
    db.add.assert_called_once()


def test_read_page_annotations_returns_requested_page_only_and_logs_size() -> None:
    doc_id = uuid4()
    page_id = uuid4()
    page = SimpleNamespace(id=page_id, page_number=3, width=612.0, height=792.0)
    chunk = SimpleNamespace(
        id=uuid4(),
        sentence_id=uuid4(),
        segment_index=0,
        text="Revenue reached $12M in Q3.",
        bboxes=[[0.1, 0.2, 0.5, 0.25]],
        chunk_type="sentence",
        table_cells=[],
        table_bbox=None,
        header_row=None,
    )
    db = MagicMock()
    with (
        patch.object(document_service, "get_page", return_value=page) as mock_get_page,
        patch.object(document_service, "chunks_for_page", return_value=[chunk]) as mock_chunks_for_page,
        patch.object(document_service.logger, "info") as mock_log_info,
    ):
        result = document_service.read_page_annotations(db, doc_id, 3)

    mock_get_page.assert_called_once_with(db, doc_id, 3)
    mock_chunks_for_page.assert_called_once_with(db, page_id)
    assert result.page_number == 3
    assert len(result.chunks) == 1
    assert result.chunks[0].page_number == 3
    mock_log_info.assert_called_once()
    assert mock_log_info.call_args.args[0] == "page_annotations_served"
    assert mock_log_info.call_args.kwargs["page_number"] == 3
    assert mock_log_info.call_args.kwargs["response_bytes"] > 0

