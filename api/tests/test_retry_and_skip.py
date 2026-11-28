from __future__ import annotations

from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from uuid import uuid4

import pytest

from app.core.config import Settings
from app.main import app
from app.schemas.documents import AuditStatus
from app.services import document_service, semantic_audit
from app.services.fact_extraction import extract_facts
from app.services.llm import FakeLLMClient, OpenAICompatibleLLMClient, _LLMHTTPError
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


def test_audit_status_skipped_calls_backwards_compatible_and_in_openapi() -> None:
    status_obj = AuditStatus(
        document_id=uuid4(),
        audit_run_id=uuid4(),
        status="done",
        stage="done",
        progress=100,
    )
    assert status_obj.skipped_calls == 0

    schema = app.openapi()["components"]["schemas"]["AuditStatus"]
    assert "skipped_calls" in schema["properties"]
    assert schema["properties"]["skipped_calls"].get("default") == 0


def test_openai_compatible_retry_exhaustion_raises_http_error() -> None:
    from pydantic import BaseModel

    class Out(BaseModel):
        ok: bool

    settings = Settings(_env_file=None, llm_provider="openai", llm_api_key="sk-mock")

    def make_429() -> HTTPError:
        return HTTPError(
            url="https://api.openai.com/v1/chat/completions",
            code=429,
            msg="Too Many Requests",
            hdrs={},  # type: ignore[arg-type]
            fp=BytesIO(b"rate limit"),
        )

    sleeps: list[float] = []
    with (
        patch("app.services.llm.urlopen", side_effect=[make_429() for _ in range(6)]),
        patch("app.services.llm.time.sleep", side_effect=sleeps.append),
        pytest.raises(_LLMHTTPError, match="429"),
    ):
        OpenAICompatibleLLMClient(settings).complete_json("sys", "prompt", Out)

    assert len(sleeps) == 5


def test_openai_compatible_does_not_retry_non_transient_401() -> None:
    from pydantic import BaseModel

    class Out(BaseModel):
        ok: bool

    settings = Settings(_env_file=None, llm_provider="openai", llm_api_key="sk-bad")
    err_401 = HTTPError(
        url="https://api.openai.com/v1/chat/completions",
        code=401,
        msg="Unauthorized",
        hdrs={},  # type: ignore[arg-type]
        fp=BytesIO(b"invalid api key"),
    )

    with (
        patch("app.services.llm.urlopen", side_effect=err_401) as mock_open,
        patch("app.services.llm.time.sleep") as mock_sleep,
        pytest.raises(_LLMHTTPError, match="401"),
    ):
        OpenAICompatibleLLMClient(settings).complete_json("sys", "prompt", Out)

    assert mock_open.call_count == 1
    mock_sleep.assert_not_called()


def test_incomplete_audit_withholds_clean_health_score_and_explains_missing_checks() -> None:
    from app.services import issue_service

    doc_id = uuid4()
    run = SimpleNamespace(
        id=uuid4(),
        status="done",
        stage="done",
        progress=100,
        skipped_calls=3,
        error=None,
        stage_timings={
            "llm_provider": "groq",
            "extraction_calls_skipped": 2,
            "extraction_batches_total": 5,
            "semantic_batches_skipped": 1,
            "semantic_batches_total": 2,
        },
    )
    db = MagicMock()
    with (
        patch.object(document_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(document_service, "latest_run", return_value=run),
        patch.object(issue_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(issue_service, "latest_run", return_value=run),
        patch.object(issue_service, "list_issues", return_value=[]),
    ):
        status_out = document_service.read_status(db, doc_id)
        health_out = issue_service.read_health(db, doc_id)

    assert status_out.incomplete is True
    assert len(status_out.incomplete_reasons) == 2
    assert "fact extraction" in status_out.incomplete_reasons[0].lower()
    assert "semantic" in status_out.incomplete_reasons[1].lower()
    assert health_out.score is None
    assert health_out.incomplete is True
    assert health_out.skipped_calls == 3


def test_mark_interrupted_runs_failed_skips_when_table_missing() -> None:
    inspector = MagicMock()
    inspector.has_table.return_value = False
    with (
        patch.object(document_service, "inspect", return_value=inspector),
        patch.object(document_service, "SessionLocal") as mock_session,
    ):
        document_service.mark_interrupted_runs_failed()

    inspector.has_table.assert_called_once_with("audit_runs")
    mock_session.assert_not_called()


def test_total_failure_budget_cutoff_and_clean_complete_audit_states() -> None:
    from app.services import issue_service

    doc_id = uuid4()
    db = MagicMock()

    # 1. Total failure: every extraction and semantic batch failed -> incomplete=True, score=None
    total_fail_run = SimpleNamespace(
        id=uuid4(),
        status="done",
        stage="done",
        progress=100,
        skipped_calls=5,
        error=None,
        stage_timings={
            "extraction_calls_skipped": 3,
            "extraction_batches_total": 3,
            "semantic_batches_skipped": 2,
            "semantic_batches_total": 2,
        },
    )
    with (
        patch.object(document_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(document_service, "latest_run", return_value=total_fail_run),
        patch.object(issue_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(issue_service, "latest_run", return_value=total_fail_run),
        patch.object(issue_service, "list_issues", return_value=[]),
    ):
        fail_status = document_service.read_status(db, doc_id)
        fail_health = issue_service.read_health(db, doc_id)
    assert fail_status.incomplete is True
    assert fail_health.score is None
    assert len(fail_status.incomplete_reasons) == 2

    # 2. Cost budget cutoff -> incomplete=True, score=None, explains cost limit
    budget_run = SimpleNamespace(
        id=uuid4(),
        status="done",
        stage="done",
        progress=100,
        skipped_calls=0,
        error=None,
        stage_timings={"llm_cost_limit_reached": True, "semantic_stopped_by_budget": True},
    )
    with (
        patch.object(document_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(document_service, "latest_run", return_value=budget_run),
        patch.object(issue_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(issue_service, "latest_run", return_value=budget_run),
        patch.object(issue_service, "list_issues", return_value=[]),
    ):
        budget_status = document_service.read_status(db, doc_id)
        budget_health = issue_service.read_health(db, doc_id)
    assert budget_status.incomplete is True
    assert budget_health.score is None
    assert any("cost limit" in reason.lower() for reason in budget_status.incomplete_reasons)

    # 3. Fully completed audit with zero findings -> incomplete=False, score=100
    clean_run = SimpleNamespace(
        id=uuid4(),
        status="done",
        stage="done",
        progress=100,
        skipped_calls=0,
        error=None,
        stage_timings={"extraction_calls_skipped": 0, "semantic_batches_skipped": 0},
    )
    with (
        patch.object(document_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(document_service, "latest_run", return_value=clean_run),
        patch.object(issue_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(issue_service, "latest_run", return_value=clean_run),
        patch.object(issue_service, "list_issues", return_value=[]),
    ):
        clean_status = document_service.read_status(db, doc_id)
        clean_health = issue_service.read_health(db, doc_id)
    assert clean_status.incomplete is False
    assert clean_status.incomplete_reasons == []
    assert clean_health.incomplete is False
    assert clean_health.score == 100

