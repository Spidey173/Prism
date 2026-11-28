import re
from collections import defaultdict
from datetime import date, datetime

from app.services.checks.types import FactRecord, Finding

_START_WORDS = {"start", "begin", "commencement"}
_END_WORDS = {"end", "finish", "completion"}
_IGNORE_STEM_WORDS = _START_WORDS | _END_WORDS | {"date", "dates"}


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _date_stem(metric: str) -> str:
    return " ".join(w for w in _words(metric) if w not in _IGNORE_STEM_WORDS)


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    clean = re.sub(r"\s*\([^)]*\)\s*$", "", value.strip()).replace(".", "").strip()
    formats = (
        "%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%d/%m/%Y",
        "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y",
        "%Y-%m", "%B %Y", "%b %Y", "%Y",
    )
    for date_format in formats:
        try:
            return datetime.strptime(clean, date_format).date()
        except ValueError:
            pass
    match = re.search(r"\b(19|20)\d{2}\b", clean)
    return date(int(match.group(0)), 1, 1) if match else None


def detect_date_order(facts: list[FactRecord]) -> list[Finding]:
    by_group: dict[tuple[str, str], list[FactRecord]] = defaultdict(list)
    for fact in facts:
        if (fact.unit_normalized or "").casefold() == "date":
            by_group[(fact.subject.casefold().strip(), _date_stem(fact.metric))].append(fact)

    findings: list[Finding] = []
    for items in by_group.values():
        starts = [fact for fact in items if any(word in _START_WORDS for word in _words(fact.metric))]
        ends = [fact for fact in items if any(word in _END_WORDS for word in _words(fact.metric))]
        seen_pairs: set[tuple[str, str]] = set()
        for start_fact in starts:
            start_date = _parse_date(start_fact.raw_value)
            if start_date is None:
                continue
            for end_fact in ends:
                p1 = " ".join((start_fact.period or "").casefold().split())
                p2 = " ".join((end_fact.period or "").casefold().split())
                if p1 and p2 and p1 != p2:
                    continue
                end_date = _parse_date(end_fact.raw_value)
                if end_date is None or end_date >= start_date:
                    continue
                key = (start_date.isoformat(), end_date.isoformat())
                if key in seen_pairs:
                    continue
                seen_pairs.add(key)
                findings.append(
                    Finding(
                        issue_type="date_order",
                        detector="date_order",
                        severity="high",
                        title="End date comes before start date",
                        explanation=f"The stated end date {end_fact.raw_value} is earlier than the start date {start_fact.raw_value}.",
                        confidence=0.99,
                        evidence=(start_fact, end_fact),
                    )
                )
    return findings
