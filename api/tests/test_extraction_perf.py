from __future__ import annotations

import json
import threading
import time
from io import BytesIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError
from uuid import uuid4

import pytest
from pydantic import BaseModel

from app.core.config import Settings
from app.schemas.facts import FactExtractionResponse, LLMUsage
from app.services import document_service, fact_extraction
from app.services.llm import (
    OpenAICompatibleLLMClient,
    _LLMHTTPError,
    disable_thinking_scope,
)


def test_extraction_filters_bare_numbers_and_batches_tables_by_token_budget() -> None:
    doc_id = uuid4()
    run = SimpleNamespace(id=uuid4(), skipped_calls=0, stage_timings={}, progress=55)
    chunks = [
        # Bare page number & non-numeric sentence -> both skipped
        (SimpleNamespace(id=uuid4(), sentence_id=uuid4(), chunk_type="sentence", text="1", header_row=None, table_cells=[]), 1),
        (SimpleNamespace(id=uuid4(), sentence_id=uuid4(), chunk_type="sentence", text="Introduction to the architecture.", header_row=None, table_cells=[]), 1),
        # Two numeric sentences across different pages -> packed into 1 batch
        (SimpleNamespace(id=uuid4(), sentence_id=uuid4(), chunk_type="sentence", text="Acme reported revenue of $1.5M in FY2025.", header_row=None, table_cells=[]), 1),
        (SimpleNamespace(id=uuid4(), sentence_id=uuid4(), chunk_type="sentence", text="Beta reported revenue of $2.0M in FY2025.", header_row=None, table_cells=[]), 2),
        # Two small tables across pages -> packed into 1 batch (not 2 separate calls)
        (SimpleNamespace(id=uuid4(), sentence_id=uuid4(), chunk_type="table", text="North | 40", header_row=0, table_cells=[{"row": 0, "col": 0, "text": "North"}, {"row": 0, "col": 1, "text": "40"}]), 1),
        (SimpleNamespace(id=uuid4(), sentence_id=uuid4(), chunk_type="table", text="South | 50", header_row=0, table_cells=[{"row": 0, "col": 0, "text": "South"}, {"row": 0, "col": 1, "text": "50"}]), 2),
    ]

    db = MagicMock()
    db.execute.return_value = chunks

    prompts: list[tuple[str, int | None]] = []

    class RecordingClient:
        def complete_json(self, _system: str, prompt: str, schema: type[BaseModel], max_tokens: int | None = None) -> BaseModel:
            prompts.append((prompt, max_tokens))
            return schema.model_validate({"facts": []})

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_provider="fake",
        llm_extraction_batch_token_budget=1800,
        llm_extraction_max_tokens=400,
    )
    fact_extraction.extract_facts(db, run, doc_id, settings, llm_client=RecordingClient())  # type: ignore[arg-type]

    # 1 sentence call + 1 batched table call = 2 calls total
    assert len(prompts) == 2
    assert run.stage_timings["extraction_calls"] == 2
    assert run.stage_timings["extraction_batches_done"] == 2
    assert run.stage_timings["extraction_batches_total"] == 2
    assert all(mt is not None and mt <= 400 for _, mt in prompts)
    # Table batch omits redundant raw 'text' when 'cells' is present
    assert '"tables"' in prompts[1][0]
    assert '"North | 40"' not in prompts[1][0]


def test_bounded_concurrency_and_per_call_logging() -> None:
    from decimal import Decimal

    doc_id = uuid4()
    run = SimpleNamespace(
        id=uuid4(),
        skipped_calls=0,
        stage_timings={},
        progress=55,
        tokens_used=0,
        estimated_cost=Decimal("0"),
    )
    # 4 tables large enough to force 4 separate calls under a tight token budget
    chunks = [
        (
            SimpleNamespace(
                id=uuid4(),
                sentence_id=uuid4(),
                chunk_type="table",
                text=f"Item {i} | 100",
                header_row=0,
                table_cells=[{"row": 0, "col": 0, "text": f"Item {i} " + ("x" * 1600)}, {"row": 0, "col": 1, "text": "100"}],
            ),
            i + 1,
        )
        for i in range(4)
    ]

    db = MagicMock()
    db.execute.return_value = chunks
    db.get.return_value = run
    active = 0
    max_active = 0
    lock = threading.Lock()
    usage_cb = fact_extraction.audit_usage_callback(db, run.id)

    class SlowConcurrentClient:
        def complete_json(self, _system: str, _prompt: str, schema: type[BaseModel], max_tokens: int | None = None) -> BaseModel:
            nonlocal active, max_active
            del max_tokens
            with lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.05)
            usage_cb(LLMUsage(input_tokens=120, output_tokens=30, latency_seconds=0.05))
            with lock:
                active -= 1
            return FactExtractionResponse(facts=[])

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        llm_provider="fake",
        llm_extraction_concurrency=2,
        llm_extraction_batch_token_budget=400,
    )
    with patch.object(fact_extraction.logger, "info") as mock_info:
        fact_extraction.extract_facts(db, run, doc_id, settings, llm_client=SlowConcurrentClient())  # type: ignore[arg-type]

    assert max_active <= 2
    assert run.stage_timings["extraction_calls"] == 4
    assert run.stage_timings["extraction_input_tokens"] == 480
    assert run.stage_timings["extraction_output_tokens"] == 120
    call_logs = [c for c in mock_info.call_args_list if c.args and c.args[0] == "fact_extraction_call"]
    assert len(call_logs) == 4
    assert all(c.kwargs["input_tokens"] == 120 and c.kwargs["output_tokens"] == 30 for c in call_logs)


def test_disable_thinking_sends_reasoning_effort_and_falls_back_on_400() -> None:
    settings = Settings(_env_file=None, llm_provider="openai", llm_api_key="sk-test")  # type: ignore[call-arg]
    seen_bodies: list[dict[str, Any]] = []

    err_400 = HTTPError(
        url="https://api.openai.com/v1/chat/completions",
        code=400,
        msg="Bad Request",
        hdrs={},  # type: ignore[arg-type]
        fp=BytesIO(b'{"error":"Unsupported parameter: reasoning_effort"}'),
    )
    ok_ctx = MagicMock()
    ok_ctx.__enter__.return_value.read.return_value = json.dumps(
        {"choices": [{"message": {"content": '{"facts":[]}'}}], "usage": {"prompt_tokens": 20, "completion_tokens": 5}}
    ).encode()

    def fake_urlopen(req: Any, timeout: int = 90) -> Any:
        del timeout
        seen_bodies.append(json.loads(req.data.decode()))
        if len(seen_bodies) == 1:
            raise err_400
        return ok_ctx

    client = OpenAICompatibleLLMClient(settings)
    with patch("app.services.llm.urlopen", side_effect=fake_urlopen), disable_thinking_scope(True):
        res = client.complete_json("sys", "prompt", FactExtractionResponse, max_tokens=200)

    assert res.facts == []
    assert seen_bodies[0].get("reasoning_effort") == "none"
    assert "reasoning_effort" not in seen_bodies[1]
    assert client.supports_reasoning_effort is False


def test_excessive_retry_after_fails_fast_so_batch_can_skip() -> None:
    settings = Settings(_env_file=None, llm_provider="groq", llm_api_key="gsk-test")  # type: ignore[call-arg]
    err_429 = HTTPError(
        url="https://api.groq.com/openai/v1/chat/completions",
        code=429,
        msg="Too Many Requests",
        hdrs={"Retry-After": "707"},  # type: ignore[arg-type]
        fp=BytesIO(b"rate limited"),
    )
    with (
        patch("app.services.llm.urlopen", side_effect=err_429),
        patch("app.services.llm.time.sleep") as mock_sleep,
        pytest.raises(_LLMHTTPError, match="429"),
    ):
        OpenAICompatibleLLMClient(settings).complete_json("sys", "prompt", FactExtractionResponse)
    mock_sleep.assert_not_called()


def test_read_status_reports_extraction_batch_progress() -> None:
    doc_id = uuid4()
    run = SimpleNamespace(
        id=uuid4(),
        status="running",
        stage="extracting",
        progress=62,
        skipped_calls=1,
        error=None,
        stage_timings={"extraction_batches_done": 12, "extraction_batches_total": 40},
    )
    db = MagicMock()
    with (
        patch.object(document_service, "get_document", return_value=SimpleNamespace(id=doc_id)),
        patch.object(document_service, "latest_run", return_value=run),
    ):
        status_out = document_service.read_status(db, doc_id)

    assert status_out.extraction_batches_done == 12
    assert status_out.extraction_batches_total == 40
    assert status_out.progress_message == "extracted 12/40 batches"
