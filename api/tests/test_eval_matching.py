from __future__ import annotations

import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))

from run_eval import PredictedIssue, _match_issues  # noqa: E402


def test_match_issues_counts_exact_missed_false_positive_duplicate_and_unsupported() -> None:
    expected = [
        {
            "type": "same_metric_conflict",
            "page": 1,
            "pages": [1, 2],
            "snippet": "$42.5M",
            "required_snippets": ["operating income", "FY2024", "$42.5M", "$38.0M"],
        },
        {
            "type": "sum_mismatch",
            "page": 1,
            "pages": [1],
            "snippet": "280",
            "required_snippets": ["250", "280"],
        },
    ]

    # Exact match + duplicate + unsupported (missing page 2 & missing value) + extra false positive
    predicted = [
        PredictedIssue(
            "same_metric_conflict",
            "same_metric_conflict",
            [1, 2],
            "Conflicting values for operating income in FY2024: $42.5M vs $38.0M",
        ),
        # Duplicate of the exact same finding -> must count as FP, not a second TP
        PredictedIssue(
            "same_metric_conflict",
            "same_metric_conflict",
            [1, 2],
            "Conflicting values for operating income in FY2024: $42.5M vs $38.0M",
        ),
        # Unsupported sum_mismatch (only mentions 280 without 250) -> must NOT match expected
        PredictedIssue(
            "sum_mismatch",
            "sum_mismatch",
            [1],
            "Table total 280 might be wrong (parts sum to 260)",
        ),
        # Pure false positive
        PredictedIssue(
            "date_order",
            "date_order",
            [2],
            "2024-01-01 vs 2023-12-01",
        ),
    ]

    tp, fp, fn, missed = _match_issues(predicted, expected)
    assert tp == 1
    assert fp == 3  # duplicate + unsupported + false positive
    assert fn == 1  # sum_mismatch with 250/280 was missed
    assert missed == [expected[1]]


def test_match_issues_rejects_partial_page_coverage_for_cross_page_issue() -> None:
    expected = [
        {
            "type": "same_metric_conflict",
            "page": 1,
            "pages": [1, 2],
            "snippet": "$42.5M",
            "required_snippets": ["operating income", "$42.5M", "$38.0M"],
        }
    ]
    partial = [
        PredictedIssue(
            "same_metric_conflict",
            "same_metric_conflict",
            [1],  # Missing page 2!
            "operating income $42.5M vs $38.0M",
        )
    ]

    tp, fp, fn, _missed = _match_issues(partial, expected)
    assert tp == 0
    assert fp == 1
    assert fn == 1

