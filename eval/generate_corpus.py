"""Generate the Phase 4 evaluation PDF corpus and expected-issue manifests."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import fitz

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent
CORPUS_DIR = ROOT / "corpus"


def _draw_table(
    page: fitz.Page,
    x0: float,
    y0: float,
    col_widths: list[float],
    row_height: float,
    rows: list[list[str]],
    *,
    bordered: bool = True,
    fontsize: float = 10.5,
) -> float:
    total_w = sum(col_widths)
    total_h = row_height * len(rows)
    if bordered:
        x = x0
        for w in [0.0, *col_widths]:
            x += w
            page.draw_line((x, y0), (x, y0 + total_h), width=0.8)
        for r in range(len(rows) + 1):
            y = y0 + r * row_height
            page.draw_line((x0, y), (x0 + total_w, y), width=0.8)

    for r_idx, row in enumerate(rows):
        x = x0 + 6
        y = y0 + r_idx * row_height + row_height * 0.68
        for c_idx, val in enumerate(row):
            page.insert_text((x, y), val, fontsize=fontsize)
            x += col_widths[c_idx]
    return y0 + total_h


def _write_doc(
    stem: str,
    pages_fn: Any,
    expected_issues: list[dict[str, Any]],
    *,
    is_clean: bool = False,
    notes: str = "",
) -> None:
    doc = fitz.open()
    pages_fn(doc)
    pdf_path = CORPUS_DIR / f"{stem}.pdf"
    doc.save(pdf_path)
    doc.close()
    _write_manifest(stem, expected_issues, is_clean=is_clean, notes=notes)


def _write_manifest(
    stem: str,
    expected_issues: list[dict[str, Any]],
    *,
    is_clean: bool = False,
    notes: str = "",
) -> None:
    manifest = {
        "document": f"{stem}.pdf",
        "is_clean": is_clean,
        "notes": notes,
        "expected_issues": expected_issues,
    }
    (CORPUS_DIR / f"{stem}.expected.json").write_text(json.dumps(manifest, indent=2) + "\n")


def _build_01_phase2() -> None:
    src = REPO_ROOT / "samples" / "phase2_planted_errors.pdf"
    dst = CORPUS_DIR / "01_phase2_planted_errors.pdf"
    shutil.copyfile(src, dst)
    _write_manifest(
        "01_phase2_planted_errors",
        [
            {"type": "same_metric_conflict", "page": 1, "pages": [1], "snippet": "$1.5M", "required_snippets": ["revenue", "FY2025", "$1.5M", "$1.2M"]},
            {"type": "percent_mismatch", "page": 1, "pages": [1], "snippet": "30%", "required_snippets": ["20.0%", "30%"]},
            {"type": "date_order", "page": 1, "pages": [1], "snippet": "April 30, 2025", "required_snippets": ["May 1, 2025", "April 30, 2025"]},
            {"type": "sum_mismatch", "page": 2, "pages": [2], "snippet": "100", "required_snippets": ["90", "100"]},
            {"type": "semantic_contradiction", "page": 3, "pages": [3, 4], "snippet": "renewed", "required_snippets": ["may be renewed", "cannot be renewed"]},
            {"type": "semantic_contradiction", "page": 3, "pages": [3, 4], "snippet": "notice", "required_snippets": ["written notice", "without giving any prior notice"]},
        ],
        notes="Reused samples/phase2_planted_errors.pdf with 5 planted error types and 2 semantic near-miss decoys.",
    )


def _build_02_balance_sheet() -> None:
    def render(doc: fitz.Document) -> None:
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((54, 60), "Northstar Holdings - Balance Sheet Excerpt", fontsize=15)
        p1.insert_text((54, 95), "Northstar Holdings reported operating income of $42.5M in FY2024.", fontsize=11)
        _draw_table(
            p1,
            54,
            130,
            [260, 140],
            26,
            [
                ["Asset Line Item", "FY2024 ($M)"],
                ["Cash and Equivalents", "120"],
                ["Accounts Receivable", "80"],
                ["Inventory", "50"],
                ["Total Current Assets", "280"],
                ["Property and Equipment", "400"],
                ["Intangible Patents", "100"],
                ["Total Non-Current Assets", "500"],
            ],
        )

        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((54, 60), "Management Commentary & Historical Comparison", fontsize=15)
        p2.insert_text((54, 95), "In the appendix summary, Northstar Holdings reported operating income of $38.0M in FY2024.", fontsize=11)
        p2.insert_text((54, 125), "For comparison, Northstar Holdings reported operating income of $35.0M in FY2023.", fontsize=11)

    _write_doc(
        "02_balance_sheet_subtotals",
        render,
        [
            {"type": "sum_mismatch", "page": 1, "pages": [1], "snippet": "280", "required_snippets": ["250", "280"]},
            {"type": "same_metric_conflict", "page": 1, "pages": [1, 2], "snippet": "$42.5M", "required_snippets": ["operating income", "FY2024", "$42.5M", "$38.0M"]},
        ],
        notes="Multi-subtotal table (one wrong, one clean decoy) + cross-page metric conflict + different-period decoy.",
    )


def _build_03_growth_metrics() -> None:
    def render(doc: fitz.Document) -> None:
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((54, 60), "Beta Corp - Annual Growth Review", fontsize=15)
        p1.insert_text((54, 95), "Beta Corp prior revenue was 200; current revenue is 250; revenue growth is 40%.", fontsize=11)
        p1.insert_text((54, 125), "Beta Corp prior headcount was 100; current headcount is 120; headcount growth is 20%.", fontsize=11)

        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((54, 60), "Segment Cost Breakdown", fontsize=15)
        _draw_table(
            p2,
            54,
            95,
            [130, 110, 110, 110],
            26,
            [
                ["Segment", "Prior Cost", "Current Cost", "Cost Growth"],
                ["Cloud", "80", "100", "10%"],
                ["Support", "50", "60", "20%"],
            ],
        )

    _write_doc(
        "03_growth_metrics",
        render,
        [
            {"type": "percent_mismatch", "page": 1, "pages": [1], "snippet": "40%", "required_snippets": ["25.0%", "40%"]},
            {"type": "percent_mismatch", "page": 2, "pages": [2], "snippet": "10%", "required_snippets": ["25.0%", "10%"]},
        ],
        notes="Prose and table percentage mismatches alongside valid percentage decoys.",
    )


def _build_04_project_schedule() -> None:
    def render(doc: fitz.Document) -> None:
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((54, 60), "Implementation & Facilities Schedule", fontsize=15)
        p1.insert_text((54, 95), "Alpha Migration start date: June 15, 2025.", fontsize=11)
        p1.insert_text((54, 120), "Alpha Migration end date: May 20, 2025.", fontsize=11)
        p1.insert_text((54, 160), "Beta Rollout start date: January 10, 2025.", fontsize=11)
        p1.insert_text((54, 185), "Beta Rollout end date: March 30, 2025.", fontsize=11)

        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((54, 60), "Lease Schedule", fontsize=15)
        p2.insert_text((54, 95), "Office Lease start date: 2026-04-01.", fontsize=11)
        p2.insert_text((54, 120), "Office Lease end date: 2026-02-15.", fontsize=11)

    _write_doc(
        "04_project_schedule",
        render,
        [
            {"type": "date_order", "page": 1, "pages": [1], "snippet": "May 20, 2025", "required_snippets": ["June 15, 2025", "May 20, 2025"]},
            {"type": "date_order", "page": 2, "pages": [2], "snippet": "2026-02-15", "required_snippets": ["2026-04-01", "2026-02-15"]},
        ],
        notes="Two reversed start/end date pairs (named month and ISO formats) plus one valid timeline decoy.",
    )


def _build_05_cross_page_metrics() -> None:
    def render(doc: fitz.Document) -> None:
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((54, 60), "Vertex Labs - Q3 Operating Metrics", fontsize=15)
        p1.insert_text((54, 95), "Vertex Labs reported active users of 18,500 in Q3 2025.", fontsize=11)
        p1.insert_text((54, 120), "Vertex Labs reported churn rate of 4.2% in Q3 2025.", fontsize=11)

        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((54, 60), "Regional Breakdown", fontsize=15)
        p2.insert_text((54, 95), "Regional breakdown notes Vertex Labs reported active users of 14,200 in Q3 2025.", fontsize=11)

        p3 = doc.new_page(width=612, height=792)
        p3.insert_text((54, 60), "Historical Appendix", fontsize=15)
        p3.insert_text((54, 95), "Historical footnote: Vertex Labs reported active users of 11,000 in Q2 2025.", fontsize=11)
        p3.insert_text((54, 120), "Audit confirms Vertex Labs reported churn rate of 4.2% in Q3 2025.", fontsize=11)

    _write_doc(
        "05_cross_page_metrics",
        render,
        [
            {"type": "same_metric_conflict", "page": 1, "pages": [1, 2], "snippet": "18,500", "required_snippets": ["active users", "Q3 2025", "18,500", "14,200"]},
        ],
        notes="Cross-page conflict on Q3 2025 active users, plus Q2 2025 period decoy and matching churn rate decoy.",
    )


def _build_06_policy_contradictions() -> None:
    def render(doc: fitz.Document) -> None:
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((54, 60), "Engineering Security and Support Policy", fontsize=15)
        p1.insert_text((54, 100), "All remote engineering employees are strictly prohibited from accessing production databases from home networks.", fontsize=10.5)
        p1.insert_text((54, 130), "Customer support tickets marked as critical priority must receive an initial engineering response within two hours.", fontsize=10.5)
        p1.insert_text((54, 160), "Employees may request reimbursement for approved home office equipment purchases up to five hundred dollars annually.", fontsize=10.5)
        p1.insert_text((54, 190), "Standard security audits are scheduled quarterly for every customer-facing web application in production.", fontsize=10.5)

        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((54, 60), "Operations Handbook Addendum", fontsize=15)
        p2.insert_text((54, 100), "Remote engineering employees may freely access production databases from home networks using standard laptops.", fontsize=10.5)
        p2.insert_text((54, 130), "Critical priority customer support tickets do not require an initial engineering response before the next business day.", fontsize=10.5)
        p2.insert_text((54, 160), "Contractors are not eligible for annual home office equipment reimbursement under the company expense policy.", fontsize=10.5)
        p2.insert_text((54, 190), "Internal administrative tools undergo an annual security audit rather than the quarterly schedule used for public apps.", fontsize=10.5)

    _write_doc(
        "06_policy_contradictions",
        render,
        [
            {"type": "semantic_contradiction", "page": 1, "pages": [1, 2], "snippet": "production databases", "required_snippets": ["production databases", "prohibited from", "may freely"]},
            {"type": "semantic_contradiction", "page": 1, "pages": [1, 2], "snippet": "critical", "required_snippets": ["critical", "within two hours", "before the next business day"]},
        ],
        notes="Two cross-page semantic contradictions and two near-miss policy exceptions (employees vs contractors; public vs internal).",
    )


def _build_07_edge_cases() -> None:
    def render(doc: fitz.Document) -> None:
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((54, 60), "Orion Inc - Edge Cases & Rounding Report", fontsize=15)
        p1.insert_text((54, 95), "Orion Inc reported annual revenue of $2.5M in FY2025.", fontsize=11)
        p1.insert_text((54, 125), "Travel Expense Summary (unruled table):", fontsize=11)
        _draw_table(
            p1,
            54,
            145,
            [200, 120],
            24,
            [
                ["Category", "Amount"],
                ["Airfare", "30"],
                ["Lodging", "40"],
                ["Total", "90"],
            ],
            bordered=False,
        )
        _draw_table(
            p1,
            54,
            270,
            [200, 120],
            24,
            [
                ["Department", "Budget"],
                ["Engineering", "100.00"],
                ["Design", "200.00"],
                ["Total", "300.50"],
            ],
            bordered=True,
        )
        p1.insert_text((54, 410), "Refunds are allowed within 30 days.", fontsize=11)
        p1.insert_text((54, 435), "No refunds are ever issued.", fontsize=11)

        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((54, 60), "Financial Notes", fontsize=15)
        p2.insert_text((54, 95), "Orion Inc reported annual revenue of $2,500,000 in FY2025.", fontsize=11)

    _write_doc(
        "07_borderless_and_edge_cases",
        render,
        [
            {"type": "sum_mismatch", "page": 1, "pages": [1], "snippet": "90", "required_snippets": ["70", "90"]},
            {"type": "semantic_contradiction", "page": 1, "pages": [1], "snippet": "refunds", "required_snippets": ["allowed within", "no refunds"]},
        ],
        notes="Stress test: unruled borderless table error, short same-page contradiction, 0.5% rounding tolerance decoy, and $2.5M vs $2,500,000 scale decoy.",
    )


def _build_08_clean_quarterly() -> None:
    def render(doc: fitz.Document) -> None:
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((54, 60), "Summit Systems - Clean Q2 2025 Report", fontsize=15)
        p1.insert_text((54, 95), "Summit Systems reported revenue of $8.4M in Q2 2025.", fontsize=11)
        p1.insert_text((54, 120), "Summit Systems prior revenue was 700; current revenue is 840; revenue growth is 20%.", fontsize=11)
        p1.insert_text((54, 145), "Platform Upgrade start date: January 15, 2025.", fontsize=11)
        p1.insert_text((54, 170), "Platform Upgrade end date: March 28, 2025.", fontsize=11)
        _draw_table(
            p1,
            54,
            205,
            [220, 140],
            26,
            [
                ["Product Line", "Q2 Revenue ($K)"],
                ["Core Analytics", "520"],
                ["Enterprise Add-ons", "320"],
                ["Total Revenue", "840"],
            ],
        )

        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((54, 60), "Regional Confirmation", fontsize=15)
        p2.insert_text((54, 95), "As confirmed by audit, Summit Systems reported revenue of $8.4M in Q2 2025.", fontsize=11)

    _write_doc(
        "08_clean_quarterly_report",
        render,
        [],
        is_clean=True,
        notes="Clean report with consistent cross-page metrics, valid table sum, valid growth percentage, and valid dates.",
    )


def _build_09_clean_agreement() -> None:
    def render(doc: fitz.Document) -> None:
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((54, 60), "Master Services Agreement - Clean Fixture", fontsize=15)
        p1.insert_text((54, 95), "Service Term start date: April 1, 2025.", fontsize=11)
        p1.insert_text((54, 120), "Service Term end date: March 31, 2026.", fontsize=11)
        p1.insert_text((54, 160), "The support plan renews automatically at each monthly anniversary unless cancelled.", fontsize=10.5)
        p1.insert_text((54, 190), "The insurance policy covers accidental water damage to the primary office property.", fontsize=10.5)

        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((54, 60), "Exceptions and Termination Rights", fontsize=15)
        p2.insert_text((54, 95), "The customer may cancel the support plan at any time without penalty prior to billing.", fontsize=10.5)
        p2.insert_text((54, 125), "The insurance policy excludes intentional water damage from coverage under all circumstances.", fontsize=10.5)

    _write_doc(
        "09_clean_service_agreement",
        render,
        [],
        is_clean=True,
        notes="Clean agreement with valid dates and non-contradictory exception clauses.",
    )


def _build_10_clean_operations() -> None:
    def render(doc: fitz.Document) -> None:
        p1 = doc.new_page(width=612, height=792)
        p1.insert_text((54, 60), "Harbor Logistics - Clean Operations Summary", fontsize=15)
        p1.insert_text((54, 95), "Harbor Logistics reported shipments of 12,400 in Q1 2025.", fontsize=11)
        p1.insert_text((54, 120), "Harbor Logistics reported shipments of 13,800 in Q2 2025.", fontsize=11)
        _draw_table(
            p1,
            54,
            155,
            [200, 120],
            26,
            [
                ["Region", "Year 2025"],
                ["East Hub", "450"],
                ["West Hub", "550"],
                ["Total Hubs", "1000"],
            ],
        )

        p2 = doc.new_page(width=612, height=792)
        p2.insert_text((54, 60), "Q3 Summary & Cost Growth", fontsize=15)
        p2.insert_text((54, 95), "Harbor Logistics reported shipments of 15,000 in Q3 2025.", fontsize=11)
        p2.insert_text((54, 125), "Harbor Logistics prior fuel cost was 400; current fuel cost is 440; fuel cost growth is 10%.", fontsize=11)

    _write_doc(
        "10_clean_operations_summary",
        render,
        [],
        is_clean=True,
        notes="Clean operations summary with different-period decoys (Q1/Q2/Q3), valid table total, and valid 10% growth.",
    )


def main() -> None:
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    _build_01_phase2()
    _build_02_balance_sheet()
    _build_03_growth_metrics()
    _build_04_project_schedule()
    _build_05_cross_page_metrics()
    _build_06_policy_contradictions()
    _build_07_edge_cases()
    _build_08_clean_quarterly()
    _build_09_clean_agreement()
    _build_10_clean_operations()
    print(f"Generated 10 corpus PDFs and manifests in {CORPUS_DIR}")


if __name__ == "__main__":
    main()

