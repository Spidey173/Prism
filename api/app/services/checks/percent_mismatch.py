import re
from collections import defaultdict
from decimal import Decimal

from app.services.checks.types import FactRecord, Finding

_BASE_WORDS = {"prior", "previous", "baseline", "starting", "original", "base"}
_CURRENT_WORDS = {"current", "latest", "ending", "final"}
_PERCENT_WORDS = {"growth", "change", "percent", "percentage", "rate", "increase", "decrease", "decline", "drop"}
_DECREASE_WORDS = {"decrease", "decline", "declined", "drop", "dropped", "reduction", "fell"}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _stem(metric: str) -> str:
    return " ".join(word for word in _words(metric) if word not in _BASE_WORDS | _CURRENT_WORDS | _PERCENT_WORDS)


def _period_compatible(left: FactRecord, right: FactRecord) -> bool:
    p1 = " ".join((left.period or "").casefold().split())
    p2 = " ".join((right.period or "").casefold().split())
    return not (p1 and p2 and p1 != p2)


def _units_compatible(left: FactRecord, right: FactRecord) -> bool:
    u1 = (left.unit_normalized or "").casefold().strip()
    u2 = (right.unit_normalized or "").casefold().strip()
    return not (u1 and u2 and u1 != u2)


def _same_table_row_if_table(a: FactRecord, b: FactRecord) -> bool:
    if a.chunk_type == "table" and a.table_row is not None and b.chunk_type == "table" and b.table_row is not None:
        return a.chunk_id == b.chunk_id and a.table_row == b.table_row
    if (a.chunk_type == "table") != (b.chunk_type == "table"):
        return True
    return True


def detect_percent_mismatch(facts: list[FactRecord]) -> list[Finding]:
    subjects: dict[str, list[FactRecord]] = defaultdict(list)
    for fact in facts:
        subjects[fact.subject.casefold().strip()].append(fact)

    findings: list[Finding] = []
    for items in subjects.values():
        percentages = [
            fact for fact in items
            if fact.comparable_value is not None and (fact.unit_normalized or "").casefold() in {"%", "percent", "percentage"}
        ]
        bases = [fact for fact in items if fact.comparable_value is not None and any(word in _BASE_WORDS for word in _words(fact.metric))]
        currents = [fact for fact in items if fact.comparable_value is not None and any(word in _CURRENT_WORDS for word in _words(fact.metric))]
        for percent in percentages:
            stem = _stem(percent.metric)
            same_chunk_bases = [b for b in bases if b.chunk_id == percent.chunk_id and _stem(b.metric) == stem] if stem else []
            same_chunk_currents = [c for c in currents if c.chunk_id == percent.chunk_id and _stem(c.metric) == stem] if stem else []
            candidate_bases = same_chunk_bases if (same_chunk_bases and same_chunk_currents) else bases
            candidate_currents = same_chunk_currents if (same_chunk_bases and same_chunk_currents) else currents

            for base in candidate_bases:
                for current in candidate_currents:
                    if percent.chunk_type == "table" and percent.table_row is not None:
                        if base.chunk_id != percent.chunk_id or base.table_row != percent.table_row:
                            continue
                        if current.chunk_id != percent.chunk_id or current.table_row != percent.table_row:
                            continue
                    elif base.chunk_type == "table" and base.table_row is not None and current.chunk_type == "table" and current.table_row is not None:
                        if base.chunk_id != current.chunk_id or base.table_row != current.table_row:
                            continue
                    if not (_period_compatible(base, current) and _period_compatible(base, percent) and _period_compatible(current, percent)):
                        continue
                    if not _units_compatible(base, current):
                        continue
                    base_value = base.comparable_value
                    current_value = current.comparable_value
                    percent_value = percent.comparable_value
                    if base_value is None or base_value == Decimal(0) or current_value is None or percent_value is None or _stem(base.metric) != _stem(current.metric):
                        continue
                    if stem and stem != _stem(base.metric):
                        continue
                    expected = (current_value - base_value) / abs(base_value) * Decimal(100)
                    effective_percent = percent_value
                    if percent_value > 0 and expected < 0 and (
                        any(w in _DECREASE_WORDS for w in _words(percent.metric))
                        or any(w in _DECREASE_WORDS for w in _words(percent.quote))
                    ):
                        effective_percent = -percent_value
                    if abs(expected - effective_percent) <= max(Decimal("1"), abs(expected) * Decimal("0.05")):
                        continue
                    findings.append(
                        Finding(
                            issue_type="percent_mismatch",
                            detector="percent_mismatch",
                            severity="med",
                            title="Stated percentage does not match the values",
                            explanation=f"The values imply {expected.quantize(Decimal('0.1'))}%, but the document states {percent.comparable_value}%.",
                            confidence=0.9,
                            evidence=(base, current, percent),
                        )
                    )
                    break
                else:
                    continue
                break
    return findings
