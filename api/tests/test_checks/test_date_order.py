from app.services.checks.date_order import detect_date_order
from tests.test_checks.helpers import fact


def test_reports_end_before_start() -> None:
    findings = detect_date_order([
        fact("Project A", "start date", None, unit="date", raw="2025-05-01"),
        fact("Project A", "end date", None, unit="date", raw="2025-04-30"),
    ])
    assert len(findings) == 1
    assert len(findings[0].evidence) == 2


def test_ignores_valid_date_order() -> None:
    assert detect_date_order([
        fact("Project A", "start date", None, unit="date", raw="2025-04-30"),
        fact("Project A", "end date", None, unit="date", raw="2025-05-01"),
    ]) == []


def test_ignores_distinct_phases_and_detects_month_year_reversal() -> None:
    valid_phases = [
        fact("Project A", "Phase 1 start date", None, unit="date", raw="2025-01-01"),
        fact("Project A", "Phase 1 end date", None, unit="date", raw="2025-03-01"),
        fact("Project A", "Phase 2 start date", None, unit="date", raw="2025-04-01"),
        fact("Project A", "Phase 2 end date", None, unit="date", raw="2025-06-01"),
    ]
    assert detect_date_order(valid_phases) == []

    reversed_months = [
        fact("Project B", "start date", None, unit="date", raw="May 2025"),
        fact("Project B", "end date", None, unit="date", raw="March 2025 (estimated)"),
    ]
    assert len(detect_date_order(reversed_months)) == 1
