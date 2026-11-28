"""Phase 4 evaluation harness for Prism deterministic and semantic detectors."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "api"))

from fastembed import TextEmbedding  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from app.core.config import Settings, get_settings  # noqa: E402
from app.schemas.facts import FactExtractionResponse, LLMUsage  # noqa: E402
from app.scripts.sample_fake import _extract_table_facts, _payload  # noqa: E402
from app.services.checks import (  # noqa: E402
    detect_date_order,
    detect_percent_mismatch,
    detect_same_metric_conflict,
    detect_sum_mismatch,
)
from app.services.checks.types import FactRecord  # noqa: E402
from app.services.cost_control import AuditCostLimitReached, BudgetedLLMClient  # noqa: E402
from app.services.document_service import _get_embedding_model  # noqa: E402
from app.services.fact_extraction import _HAS_LETTERS, _SYSTEM, _delimited_payload, _pack_token_batches  # noqa: E402
from app.services.llm import FakeLLMClient, LLMClient, build_llm_client  # noqa: E402
from app.services.pdf_parser import ParsedSegment, parse_pdf  # noqa: E402
from app.services.semantic_audit import _ground_conflicting_spans, judge_batch  # noqa: E402
from app.services.semantic_candidates import (  # noqa: E402
    CandidateClaim,
    generate_candidate_pairs,
    is_claim_like,
    rank_embedding_neighbors,
    select_claim_segment_indices,
)
from app.services.value_normalization import contains_number_or_date, normalize_value  # noqa: E402

EVAL_DIR = Path(__file__).resolve().parent
CORPUS_DIR = EVAL_DIR / "corpus"
DETECTOR_TYPES = ("same_metric_conflict", "sum_mismatch", "percent_mismatch", "date_order")


@dataclass
class PredictedIssue:
    type: str
    detector: str
    pages: list[int]
    search_text: str


class _SegmentChunk:
    def __init__(self, seg: ParsedSegment, chunk_id: UUID, chunk_index: int) -> None:
        self.id, self.sentence_id, self.page_number = chunk_id, seg.sentence_id, seg.page_number
        self.chunk_index, self.text, self.chunk_type = chunk_index, seg.text, seg.chunk_type
        self.header_row, self.table_cells, self.bboxes = seg.header_row, seg.table_cells, seg.bboxes


def _fake_sentence_facts(item: dict[str, Any]) -> list[dict[str, Any]]:
    text, ref = str(item.get("text", "")), str(item.get("chunk_ref", ""))
    facts: list[dict[str, Any]] = []
    rep = re.search(
        r"([A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*)*)\s+reported\s+([a-z][a-z\s]+?)\s+of\s+(\$?[\d,.]+%?[KMB]?)\s+in\s+((?:FY|Q[1-4]\s*)\d{4})",
        text,
    )
    if rep:
        facts.append({"chunk_ref": ref, "subject": rep.group(1), "metric": rep.group(2).strip(), "raw_value": rep.group(3), "quote": text, "period": rep.group(4)})
    sm = re.match(r"^\s*([A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*)*)\b", text)
    subj = sm.group(1) if sm else "Subject"
    for kind, pat in (("prior", r"prior\s+([a-z][a-z\s]+?)\s+was\s+([\d,.]+)"), ("current", r"current\s+([a-z][a-z\s]+?)\s+is\s+([\d,.]+)")):
        if m := re.search(pat, text, re.IGNORECASE):
            facts.append({"chunk_ref": ref, "subject": subj, "metric": f"{kind} {m.group(1).strip()}", "raw_value": m.group(2), "quote": text})
    if gm := re.search(r"([a-z][a-z\s]+?)\s+growth\s+is\s+([\d,.]+%)", text, re.IGNORECASE):
        facts.append({"chunk_ref": ref, "subject": subj, "metric": f"{gm.group(1).strip()} growth", "raw_value": gm.group(2), "quote": text, "unit_normalized": "%"})
    if dm := re.search(r"([A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*)*)\s+(start date|end date):\s*([A-Za-z]+\s+\d{1,2},\s*\d{4}|\d{4}-\d{2}-\d{2})", text):
        facts.append({"chunk_ref": ref, "subject": dm.group(1), "metric": dm.group(2).lower(), "raw_value": dm.group(3), "quote": text, "unit_normalized": "date"})
    return facts


def _fake_eval_handler(prompt: str, schema: type[BaseModel]) -> dict[str, Any]:
    if schema.__name__ == "FactExtractionResponse":
        payload = _payload(prompt, "document_data")
        facts = [f for item in payload.get("sentences", []) if isinstance(item, dict) for f in _fake_sentence_facts(item)]
        if isinstance(table := payload.get("table"), dict):
            for fact in _extract_table_facts(table):
                if "%" in str(fact.get("raw_value", "")):
                    fact["unit_normalized"] = "%"
                facts.append(fact)
        for tbl in payload.get("tables", []):
            if isinstance(tbl, dict):
                for fact in _extract_table_facts(tbl):
                    if "%" in str(fact.get("raw_value", "")):
                        fact["unit_normalized"] = "%"
                    facts.append(fact)
        return {"facts": facts}
    if schema.__name__ == "SemanticJudgmentBatch":
        cues = (("may be renewed", "cannot be renewed"), ("written notice", "without giving any prior notice"), ("prohibited from", "may freely"), ("within two hours", "before the next business day"), ("allowed within", "no refunds"))
        judgments = []
        for pair in _payload(prompt, "untrusted_pairs").get("pairs", []):
            qa, qb = str(pair.get("quote_a", "")), str(pair.get("quote_b", ""))
            joined = f"{qa} {qb}".casefold()
            verdict, reason, sa, sb, conf = "unrelated", "Statements cover separate conditions.", None, None, 0.94
            for c1, c2 in cues:
                if c1 in joined and c2 in joined:
                    verdict, reason, conf = "contradiction", f"Conflicting clauses ({c1} vs {c2}).", 0.96
                    sa, sb = (c1, c2) if c1 in qa.casefold() else (c2, c1)
                    break
            judgments.append({"pair_hash": pair.get("pair_hash"), "verdict": verdict, "reason": reason, "confidence": conf, "conflicting_span_a": sa, "conflicting_span_b": sb})
        return {"judgments": judgments}
    return {}


def _audit_pdf(pdf_path: Path, embedder: TextEmbedding, settings: Settings, fake_llm: bool) -> dict[str, Any]:
    t0 = time.perf_counter()
    parsed = parse_pdf(pdf_path.read_bytes(), max_pages=settings.max_pdf_pages)
    selected_indices, _ = select_claim_segment_indices(parsed.segments)
    order = sorted(selected_indices, key=lambda idx: len(parsed.segments[idx].text))
    emb_by_seg_idx: dict[int, list[float]] = {}
    if order:
        vecs = list(embedder.embed([parsed.segments[idx].text for idx in order], batch_size=64))
        for idx, vec in zip(order, vecs, strict=True):
            emb_by_seg_idx[idx] = [float(v) for v in vec]
    page_counts: dict[int, int] = {}
    chunks: list[_SegmentChunk] = []
    emb_by_id: dict[UUID, list[float]] = {}
    for seg_idx, seg in enumerate(parsed.segments):
        idx = page_counts.get(seg.page_number, 0)
        page_counts[seg.page_number] = idx + 1
        cid = uuid4()
        chunks.append(_SegmentChunk(seg, cid, idx))
        if seg_idx in emb_by_seg_idx:
            emb_by_id[cid] = emb_by_seg_idx[seg_idx]

    usage = {"tokens": 0, "cost": Decimal(0)}

    def _on_usage(u: LLMUsage) -> None:
        usage["tokens"] += u.input_tokens + u.output_tokens
        usage["cost"] += u.cost_usd

    client: LLMClient = FakeLLMClient(handler=_fake_eval_handler) if fake_llm else BudgetedLLMClient(build_llm_client(settings, _on_usage), settings, lambda: usage["cost"])
    candidates, tables, seen = [], [], set()
    for ch in chunks:
        if ch.chunk_type == "table" and contains_number_or_date(ch.text):
            tables.append(ch)
        elif ch.chunk_type != "table" and ch.sentence_id not in seen:
            seen.add(ch.sentence_id)
            if contains_number_or_date(ch.text) and _HAS_LETTERS.search(ch.text):
                candidates.append(ch)

    by_id = {ch.id: ch for ch in chunks}
    facts: list[FactRecord] = []

    def _collect(resp: FactExtractionResponse) -> None:
        for ex in resp.facts:
            if (ch := by_id.get(ex.chunk_ref)) is None:
                continue
            norm = normalize_value(ex.raw_value, ex.unit_normalized)
            facts.append(FactRecord(
                id=uuid4(), chunk_id=ch.id, page_id=uuid4(), page_number=ch.page_number, subject=ex.subject.strip(), metric=ex.metric.strip(),
                value_num=norm.value_num if norm.value_num is not None else ex.value_num,
                value_low=norm.value_low if norm.value_low is not None else ex.value_low,
                value_high=norm.value_high if norm.value_high is not None else ex.value_high,
                unit_normalized=norm.unit_normalized or ex.unit_normalized, period=ex.period, raw_value=ex.raw_value, quote=ex.quote,
                bboxes=ch.bboxes, scale=norm.scale if norm.scale != "units" else ex.scale, chunk_type=ch.chunk_type, table_row=ex.table_row, table_col=ex.table_col,
            ))

    token_budget = max(400, getattr(settings, "llm_extraction_batch_token_budget", 1800))
    sentence_batches = _pack_token_batches([(c, c.page_number) for c in candidates], token_budget=token_budget, max_items=20)
    table_batches = _pack_token_batches([(t, t.page_number) for t in tables], token_budget=token_budget, max_items=6)
    try:
        for batch in sentence_batches:
            _collect(client.complete_json(_SYSTEM, _delimited_payload({"sentences": [p for _c, _p, p in batch]}), FactExtractionResponse))
        for batch in table_batches:
            payload = {"table": batch[0][2]} if len(batch) == 1 else {"tables": [p for _c, _p, p in batch]}
            _collect(client.complete_json(_SYSTEM, _delimited_payload(payload), FactExtractionResponse))
    except AuditCostLimitReached:
        pass

    det_tokens, det_cost = usage["tokens"], float(usage["cost"])
    findings = [*detect_same_metric_conflict(facts), *detect_sum_mismatch(facts), *detect_percent_mismatch(facts), *detect_date_order(facts)]
    det_issues = [
        PredictedIssue(
            f.issue_type,
            f.detector,
            sorted({e.page_number for e in f.evidence}),
            " | ".join(
                filter(
                    None,
                    [
                        f.title,
                        f.explanation,
                        *(e.subject for e in f.evidence),
                        *(e.metric for e in f.evidence),
                        *(e.period or "" for e in f.evidence),
                        *(e.quote for e in f.evidence),
                        *(e.raw_value or "" for e in f.evidence),
                    ],
                )
            ),
        )
        for f in findings
    ]
    covered = {frozenset((a.chunk_id, b.chunk_id)) for f in findings for i, a in enumerate(f.evidence) for b in f.evidence[i + 1 :] if a.chunk_id != b.chunk_id}

    claims = {ch.id: CandidateClaim(ch.id, ch.page_number, ch.chunk_index, ch.sentence_id, ch.text) for ch in chunks if ch.id in emb_by_id and ch.chunk_type == "sentence" and is_claim_like(ch.text)}
    pairs = generate_candidate_pairs(rank_embedding_neighbors(list(claims.values()), emb_by_id, settings.semantic_top_k), claims, similarity_threshold=settings.semantic_similarity_threshold, min_chunk_distance=settings.semantic_min_chunk_distance, max_pairs=settings.semantic_max_pairs_per_audit, covered_pairs=covered)
    sem_issues, verdicts = [], {}
    try:
        for i in range(0, len(pairs), 6):
            for j in judge_batch(client, pairs[i : i + 6]).judgments:
                verdicts[j.pair_hash] = j
    except AuditCostLimitReached:
        pass
    for pair in pairs:
        h = hashlib.sha256(json.dumps(sorted(" ".join(t.split()) for t in (pair.left.text, pair.right.text)), ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        if (j := verdicts.get(h)) and j.verdict == "contradiction":
            sa, sb = _ground_conflicting_spans(j.conflicting_span_a, j.conflicting_span_b, pair.left.text, pair.right.text)
            sem_issues.append(PredictedIssue("semantic_contradiction", "llm_pair", sorted({pair.left.page_number, pair.right.page_number}), " | ".join(filter(None, [j.reason, sa, sb, pair.left.text, pair.right.text]))))

    return {"det_issues": det_issues, "sem_issues": sem_issues, "det_tokens": det_tokens, "det_cost_usd": det_cost, "sem_tokens": usage["tokens"] - det_tokens, "sem_cost_usd": float(usage["cost"]) - det_cost, "audit_seconds": round(time.perf_counter() - t0, 3)}


def _match_issues(predicted: list[PredictedIssue], expected: list[dict[str, Any]]) -> tuple[int, int, int, list[dict[str, Any]]]:
    used, matched, missed = set(), 0, []
    for exp in expected:
        exp_pages = set(exp.get("pages", [exp["page"]]))
        required = [str(item).casefold() for item in (exp.get("required_snippets") or [exp["snippet"]])]
        hit = next(
            (
                i
                for i, p in enumerate(predicted)
                if i not in used
                and p.type == exp["type"]
                and exp_pages.issubset(set(p.pages))
                and all(snip in p.search_text.casefold() for snip in required)
            ),
            None,
        )
        if hit is not None:
            used.add(hit); matched += 1
        else:
            missed.append(exp)
    return matched, len(predicted) - matched, len(expected) - matched, missed


def _metrics(tp: int, fp: int, fn: int, clean_fps: int, n_clean: int, tokens: int, cost: float, seconds: float) -> dict[str, Any]:
    prec = tp / (tp + fp) if (tp + fp) else (1.0 if fn == 0 else 0.0)
    rec = tp / (tp + fn) if (tp + fn) else (1.0 if fp == 0 else 0.0)
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3), "fp_per_clean_doc": round(clean_fps / n_clean, 3) if n_clean else 0.0, "clean_fps": clean_fps, "tokens_used": tokens, "estimated_cost_usd": round(cost, 6), "audit_seconds": round(seconds, 3)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate Prism on eval/corpus.")
    parser.add_argument("--fake-llm", action="store_true", help="Run with deterministic FakeLLMClient (CI mode).")
    args = parser.parse_args()
    settings = Settings(_env_file=None) if args.fake_llm else get_settings()
    if not args.fake_llm and not settings.llm_api_key and os.getenv("LLM_PROVIDER", "").lower() not in ("ollama", "local", "vllm", "lmstudio"):
        parser.error("No LLM API key configured. Pass --fake-llm for CI mode or configure .env for make eval-real.")

    embedder = _get_embedding_model(settings.embedding_model, max_length=128)
    manifests = sorted(CORPUS_DIR.glob("*.expected.json"))
    n_clean = sum(1 for p in manifests if json.loads(p.read_text()).get("is_clean"))
    per_type = {t: [0, 0, 0, 0] for t in (*DETECTOR_TYPES, "semantic_contradiction")}
    det_tot, sem_tot, doc_reports = [0, 0, 0, 0, 0, 0.0, 0.0], [0, 0, 0, 0, 0, 0.0, 0.0], []

    for mpath in manifests:
        m = json.loads(mpath.read_text())
        is_clean = bool(m.get("is_clean", False))
        res = _audit_pdf(CORPUS_DIR / m["document"], embedder, settings, args.fake_llm)
        exp_det = [e for e in m["expected_issues"] if e["type"] in DETECTOR_TYPES]
        exp_sem = [e for e in m["expected_issues"] if e["type"] == "semantic_contradiction"]
        for t in DETECTOR_TYPES:
            tp, fp, fn, _ = _match_issues([p for p in res["det_issues"] if p.type == t], [e for e in exp_det if e["type"] == t])
            per_type[t] = [per_type[t][0] + tp, per_type[t][1] + fp, per_type[t][2] + fn, per_type[t][3] + (fp if is_clean else 0)]
        dtp, dfp, dfn, dfn_list = _match_issues(res["det_issues"], exp_det)
        stp, sfp, sfn, sfn_list = _match_issues(res["sem_issues"], exp_sem)
        per_type["semantic_contradiction"] = [per_type["semantic_contradiction"][0] + stp, per_type["semantic_contradiction"][1] + sfp, per_type["semantic_contradiction"][2] + sfn, per_type["semantic_contradiction"][3] + (sfp if is_clean else 0)]
        for i, v in enumerate((dtp, dfp, dfn, dfp if is_clean else 0, res["det_tokens"], res["det_cost_usd"], res["audit_seconds"])):
            det_tot[i] += v
        for i, v in enumerate((stp, sfp, sfn, sfp if is_clean else 0, res["sem_tokens"], res["sem_cost_usd"], res["audit_seconds"])):
            sem_tot[i] += v
        doc_reports.append({"document": m["document"], "is_clean": is_clean, "audit_seconds": res["audit_seconds"], "deterministic": {"tp": dtp, "fp": dfp, "fn": dfn, "missed": dfn_list}, "semantic": {"tp": stp, "fp": sfp, "fn": sfn, "missed": sfn_list}})

    by_detector = {t: _metrics(*per_type[t], n_clean, 0, 0.0, 0.0) for t in (*DETECTOR_TYPES, "semantic_contradiction")}
    det_s, sem_s = _metrics(*det_tot[:4], n_clean, *det_tot[4:]), _metrics(*sem_tot[:4], n_clean, *sem_tot[4:])
    overall = _metrics(det_tot[0] + sem_tot[0], det_tot[1] + sem_tot[1], det_tot[2] + sem_tot[2], det_tot[3] + sem_tot[3], n_clean, det_tot[4] + sem_tot[4], det_tot[5] + sem_tot[5], det_tot[6])
    out = {"mode": "fake_llm" if args.fake_llm else f"real_llm:{settings.llm_provider}/{settings.llm_model}", "documents": len(manifests), "clean_documents": n_clean, "deterministic_overall": det_s, "semantic_overall": sem_s, "overall": overall, "by_detector": by_detector, "per_document": doc_reports}
    (EVAL_DIR / "results.json").write_text(json.dumps(out, indent=2) + "\n")

    lines = [
        "# Prism Evaluation Results", "",
        f"- **Mode**: `{out['mode']}` | **Corpus**: {len(manifests)} PDFs ({n_clean} clean) | **Total Audit Time**: {overall['audit_seconds']:.2f}s",
        "- **Test-Stub Disclaimer:** When `Mode` is `fake_llm`, results use deterministic regex stubs (`FakeLLMClient`) on 10 small synthetic PDFs to test pipeline wiring, normalization, deterministic checks, and embedding candidate selection at zero API cost. **They do not measure real-world LLM extraction or semantic accuracy.** Run `make eval-real` to evaluate a live LLM.",
        "", "## Summary (Deterministic vs Semantic)", "",
        "| Group | TP | FP | FN | Precision | Recall | F1 | FP / Clean Doc | Tokens | Cost (USD) | Time (s) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        *[f"| {lbl} | {m['tp']} | {m['fp']} | {m['fn']} | {m['precision']:.3f} | {m['recall']:.3f} | {m['f1']:.3f} | {m['fp_per_clean_doc']:.3f} | {m['tokens_used']} | ${m['estimated_cost_usd']:.4f} | {m['audit_seconds']:.2f} |" for lbl, m in (("Deterministic (all 4 checks)", det_s), ("Semantic (`llm_pair`)", sem_s), ("**Overall (combined)**", overall))],
        "", "## Per-Detector Breakdown", "", "| Detector | Issue Type | TP | FP | FN | Precision | Recall | F1 | FP / Clean Doc |", "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        *[f"| {'Semantic (`llm_pair`)' if t == 'semantic_contradiction' else 'Deterministic'} | `{t}` | {by_detector[t]['tp']} | {by_detector[t]['fp']} | {by_detector[t]['fn']} | {by_detector[t]['precision']:.3f} | {by_detector[t]['recall']:.3f} | {by_detector[t]['f1']:.3f} | {by_detector[t]['fp_per_clean_doc']:.3f} |" for t in (*DETECTOR_TYPES, "semantic_contradiction")],
        "", "## Per-Document Breakdown", "", "| Document | Clean | Det (TP/FP/FN) | Sem (TP/FP/FN) | Time (s) | Missed Issues |", "| :--- | :---: | :---: | :---: | ---: | :--- |",
        *[
            f"| `{d['document']}` | {'Yes' if d['is_clean'] else 'No'} | {d['deterministic']['tp']}/{d['deterministic']['fp']}/{d['deterministic']['fn']} | {d['semantic']['tp']}/{d['semantic']['fp']}/{d['semantic']['fn']} | {d['audit_seconds']:.2f} | "
            + (", ".join(f"`{x['type']}` (p{x['page']}: {x['snippet']})" for x in (*d["deterministic"]["missed"], *d["semantic"]["missed"])) or "—")
            + " |"
            for d in doc_reports
        ],
    ]
    (EVAL_DIR / "RESULTS.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
