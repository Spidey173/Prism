"""Measure table prompt token counts with and without bounding-box coordinates."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "api"))

from app.services.fact_extraction import _chunk_payload, _delimited_payload  # noqa: E402
from app.services.pdf_parser import ParsedSegment, parse_pdf  # noqa: E402


def _approx_tokens(text: str) -> int:
    # Standard ~4 characters per token approximation (no tiktoken dependency).
    return math.ceil(len(text) / 4)


def _table_payload_with_bboxes(segment: ParsedSegment) -> dict[str, Any]:
    return {
        "chunk_ref": str(segment.sentence_id),
        "page": segment.page_number,
        "text": segment.text,
        "chunk_type": "table",
        "header_row": segment.header_row,
        "table_bbox": segment.table_bbox,
        "cells": [
            {
                "row": cell["row"],
                "col": cell["col"],
                "text": str(cell.get("text", "")).strip(),
                "bbox": cell.get("bbox"),
            }
            for cell in (segment.table_cells or [])
            if str(cell.get("text", "")).strip()
        ],
    }


class _ChunkShim:
    def __init__(self, seg: ParsedSegment) -> None:
        self.id = seg.sentence_id
        self.text = seg.text
        self.chunk_type = seg.chunk_type
        self.header_row = seg.header_row
        self.table_cells = seg.table_cells


def measure_corpus_tables(corpus_dir: Path) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for pdf_path in sorted(corpus_dir.glob("*.pdf")):
        parsed = parse_pdf(pdf_path.read_bytes())
        for idx, seg in enumerate(parsed.segments):
            if seg.chunk_type != "table":
                continue
            with_bbox_prompt = _delimited_payload({"table": _table_payload_with_bboxes(seg)})
            without_bbox_prompt = _delimited_payload({"table": _chunk_payload(_ChunkShim(seg), seg.page_number)})  # type: ignore[arg-type]
            tok_before = _approx_tokens(with_bbox_prompt)
            tok_after = _approx_tokens(without_bbox_prompt)
            reduction = ((tok_before - tok_after) / tok_before * 100.0) if tok_before else 0.0
            rows.append(
                {
                    "document": pdf_path.name,
                    "page": seg.page_number,
                    "table_index": idx,
                    "cells": len([c for c in seg.table_cells if str(c.get("text", "")).strip()]),
                    "chars_with_bbox": len(with_bbox_prompt),
                    "chars_without_bbox": len(without_bbox_prompt),
                    "tokens_with_bbox": tok_before,
                    "tokens_without_bbox": tok_after,
                    "reduction_pct": round(reduction, 1),
                }
            )

    total_before = sum(r["tokens_with_bbox"] for r in rows)
    total_after = sum(r["tokens_without_bbox"] for r in rows)
    overall_pct = ((total_before - total_after) / total_before * 100.0) if total_before else 0.0
    return {
        "method": "chars_div_4_ceil",
        "table_count": len(rows),
        "total_tokens_with_bbox": total_before,
        "total_tokens_without_bbox": total_after,
        "overall_reduction_pct": round(overall_pct, 1),
        "tables": rows,
    }


def main() -> None:
    report = measure_corpus_tables(Path(__file__).resolve().parent / "corpus")
    print(f"Token counting method: {report['method']} (ceil(len(prompt) / 4))")
    print(f"Tables measured: {report['table_count']}")
    for row in report["tables"]:
        print(
            f"  {row['document']} (p{row['page']}, {row['cells']} cells): "
            f"{row['tokens_with_bbox']} -> {row['tokens_without_bbox']} tokens ({row['reduction_pct']}% reduction)"
        )
    print(
        f"Total: {report['total_tokens_with_bbox']} -> {report['total_tokens_without_bbox']} tokens "
        f"({report['overall_reduction_pct']}% reduction)"
    )
    if "--json" in sys.argv:
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()

