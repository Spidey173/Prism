from collections import defaultdict
from decimal import Decimal

from app.services.checks.types import FactRecord, Finding


def _key(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


def _units_compatible(left: FactRecord, right: FactRecord) -> bool:
    u1 = (left.unit_normalized or "").casefold().strip()
    u2 = (right.unit_normalized or "").casefold().strip()
    if u1 and u2 and u1 != u2:
        return False
    return True


def _different(left: FactRecord, right: FactRecord) -> bool:
    if not _units_compatible(left, right):
        return False
    left_value = left.comparable_value
    right_value = right.comparable_value
    if left_value is None or right_value is None:
        return False
    tolerance = max(Decimal("0.01"), max(abs(left_value), abs(right_value)) * Decimal("0.005"))
    return abs(left_value - right_value) > tolerance


def detect_same_metric_conflict(facts: list[FactRecord]) -> list[Finding]:
    groups: dict[tuple[str, str, str], list[FactRecord]] = defaultdict(list)
    for fact in facts:
        if fact.comparable_value is not None:
            groups[(_key(fact.subject), _key(fact.metric), _key(fact.period))].append(fact)

    findings: list[Finding] = []
    for (_subject, _metric, period), items in groups.items():
        # Sub-group by explicit unit when multiple distinct units exist for the same metric
        by_unit: dict[str, list[FactRecord]] = defaultdict(list)
        unitless: list[FactRecord] = []
        for fact in items:
            u = _key(fact.unit_normalized)
            if u:
                by_unit[u].append(fact)
            else:
                unitless.append(fact)

        unit_buckets = list(by_unit.values()) if by_unit else [unitless]
        if by_unit and unitless:
            # Attach unitless facts (e.g. bare table numbers) only when there is a single explicit unit
            if len(unit_buckets) == 1:
                unit_buckets[0] = [*unit_buckets[0], *unitless]
            else:
                unit_buckets.append(unitless)

        for bucket in unit_buckets:
            distinct: list[FactRecord] = []
            for fact in bucket:
                if not distinct:
                    distinct.append(fact)
                elif len(distinct) == 1 and _different(fact, distinct[0]):
                    distinct.append(fact)
            if len(distinct) < 2:
                continue
            first, second = distinct[0], distinct[1]
            findings.append(
                Finding(
                    issue_type="same_metric_conflict",
                    detector="same_metric_conflict",
                    severity="high",
                    title=f"Conflicting values for {first.metric}",
                    explanation=(
                        f"The document reports {first.raw_value or first.comparable_value} and {second.raw_value or second.comparable_value} for the same "
                        f"metric{f' in {period}' if period else ''}."
                    ),
                    confidence=0.98,
                    evidence=(first, second),
                )
            )
    return findings
