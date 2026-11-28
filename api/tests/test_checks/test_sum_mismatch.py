from uuid import uuid4

from app.services.checks.sum_mismatch import detect_sum_mismatch
from tests.test_checks.helpers import fact


def test_reports_incorrect_table_total() -> None:
    table_id = uuid4()
    rows = [fact("North", "Revenue", "40", chunk_type="table", chunk_id=table_id), fact("South", "Revenue", "50", chunk_type="table", chunk_id=table_id), fact("Total", "Revenue", "100", chunk_type="table", chunk_id=table_id)]
    assert len(detect_sum_mismatch(rows)) == 1


def test_ignores_correct_total_and_non_table_claims() -> None:
    table_id = uuid4()
    correct = [fact("North", "Revenue", "40", chunk_type="table", chunk_id=table_id), fact("South", "Revenue", "50", chunk_type="table", chunk_id=table_id), fact("Total", "Revenue", "90", chunk_type="table", chunk_id=table_id)]
    prose = [fact("North", "Revenue", "40"), fact("South", "Revenue", "50"), fact("Total", "Revenue", "100")]
    assert detect_sum_mismatch(correct) == []
    assert detect_sum_mismatch(prose) == []


def test_handles_multiple_subtotals_without_false_positives() -> None:
    table_id = uuid4()
    # Structured table with 2 subtotals: Total Current Assets and Total Non-Current Assets
    grid_facts = [
        # Multi-line header with year 2024 at row 1
        fact("Year", "Period", "2024", chunk_type="table", chunk_id=table_id, table_row=1, table_col=1),
        # Current assets section
        fact("Cash", "Revenue", "10", chunk_type="table", chunk_id=table_id, table_row=2, table_col=1),
        fact("Receivables", "Revenue", "20", chunk_type="table", chunk_id=table_id, table_row=3, table_col=1),
        fact("Total Current Assets", "Revenue", "30", chunk_type="table", chunk_id=table_id, table_row=4, table_col=1),
        # Non-current assets section
        fact("Property", "Revenue", "40", chunk_type="table", chunk_id=table_id, table_row=5, table_col=1),
        fact("Equipment", "Revenue", "50", chunk_type="table", chunk_id=table_id, table_row=6, table_col=1),
        fact("Total Non-Current Assets", "Revenue", "90", chunk_type="table", chunk_id=table_id, table_row=7, table_col=1),
    ]
    # In the old code, this would produce false positive errors because it lumped all rows together
    assert detect_sum_mismatch(grid_facts) == []


def test_reports_error_in_specific_subtotal_block() -> None:
    table_id = uuid4()
    grid_facts = [
        # Correct first block: 10 + 20 = 30
        fact("Cash", "Revenue", "10", chunk_type="table", chunk_id=table_id, table_row=1, table_col=1),
        fact("Receivables", "Revenue", "20", chunk_type="table", chunk_id=table_id, table_row=2, table_col=1),
        fact("Total Current Assets", "Revenue", "30", chunk_type="table", chunk_id=table_id, table_row=3, table_col=1),
        # Erroneous second block: 40 + 50 = 90, but total stated as 100
        fact("Property", "Revenue", "40", chunk_type="table", chunk_id=table_id, table_row=4, table_col=1),
        fact("Equipment", "Revenue", "50", chunk_type="table", chunk_id=table_id, table_row=5, table_col=1),
        fact("Total Non-Current Assets", "Revenue", "100", chunk_type="table", chunk_id=table_id, table_row=6, table_col=1),
    ]
    findings = detect_sum_mismatch(grid_facts)
    assert len(findings) == 1
    assert "Total Non-Current Assets" in [e.subject for e in findings[0].evidence]


def test_column_header_containing_total_does_not_skip_vertical_sum_check() -> None:
    table_id = uuid4()
    grid_facts = [
        fact("Travel", "Total Cost", "40", chunk_type="table", chunk_id=table_id, table_row=1, table_col=1),
        fact("Lodging", "Total Cost", "50", chunk_type="table", chunk_id=table_id, table_row=2, table_col=1),
        fact("Total", "Total Cost", "100", chunk_type="table", chunk_id=table_id, table_row=3, table_col=1),
    ]
    findings = detect_sum_mismatch(grid_facts)
    assert len(findings) == 1


def test_valid_grand_total_after_subtotals_is_not_flagged_and_wrong_grand_total_is_flagged() -> None:
    valid_id = uuid4()
    valid_grid = [
        fact("Cash", "Amount", "10", chunk_type="table", chunk_id=valid_id, table_row=1, table_col=1),
        fact("Receivables", "Amount", "20", chunk_type="table", chunk_id=valid_id, table_row=2, table_col=1),
        fact("Total Current Assets", "Amount", "30", chunk_type="table", chunk_id=valid_id, table_row=3, table_col=1),
        fact("Goodwill", "Amount", "40", chunk_type="table", chunk_id=valid_id, table_row=4, table_col=1),
        fact("Patents", "Amount", "50", chunk_type="table", chunk_id=valid_id, table_row=5, table_col=1),
        fact("Total Assets", "Amount", "120", chunk_type="table", chunk_id=valid_id, table_row=6, table_col=1),
    ]
    assert detect_sum_mismatch(valid_grid) == []

    bad_id = uuid4()
    bad_grid = [
        fact("Cash", "Amount", "10", chunk_type="table", chunk_id=bad_id, table_row=1, table_col=1),
        fact("Receivables", "Amount", "20", chunk_type="table", chunk_id=bad_id, table_row=2, table_col=1),
        fact("Total Current Assets", "Amount", "30", chunk_type="table", chunk_id=bad_id, table_row=3, table_col=1),
        fact("Property", "Amount", "40", chunk_type="table", chunk_id=bad_id, table_row=4, table_col=1),
        fact("Equipment", "Amount", "50", chunk_type="table", chunk_id=bad_id, table_row=5, table_col=1),
        fact("Total Non-Current Assets", "Amount", "90", chunk_type="table", chunk_id=bad_id, table_row=6, table_col=1),
        fact("Total Assets", "Amount", "150", chunk_type="table", chunk_id=bad_id, table_row=7, table_col=1),
    ]
    findings = detect_sum_mismatch(bad_grid)
    assert len(findings) == 1
    assert "Total Assets" in [e.subject for e in findings[0].evidence]


def test_ignores_percent_rows_inside_numeric_column() -> None:
    table_id = uuid4()
    grid_facts = [
        fact("Revenue", "Amount", "100", chunk_type="table", chunk_id=table_id, table_row=1, table_col=1, unit="USD"),
        fact("Services", "Amount", "50", chunk_type="table", chunk_id=table_id, table_row=2, table_col=1, unit="USD"),
        fact("Margin", "Amount", "30", chunk_type="table", chunk_id=table_id, table_row=3, table_col=1, unit="%"),
        fact("Total Revenue", "Amount", "150", chunk_type="table", chunk_id=table_id, table_row=4, table_col=1, unit="USD"),
    ]
    assert detect_sum_mismatch(grid_facts) == []
