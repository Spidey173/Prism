from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID


@dataclass(frozen=True)
class CandidateClaim:
    id: UUID
    page_number: int
    chunk_index: int
    sentence_id: UUID
    text: str


@dataclass(frozen=True)
class CandidatePair:
    left: CandidateClaim
    right: CandidateClaim
    similarity: float

    @property
    def ids(self) -> frozenset[UUID]:
        return frozenset((self.left.id, self.right.id))


_CAPTION_START = re.compile(r"^(?:fig(?:ure)?\.?|table|exhibit|chart|appendix)\s*\d*\b", re.IGNORECASE)
_DIGIT_OR_PERCENT_OR_DATE = re.compile(
    r"\d|%|"
    r"\b(?:percent|percentage|january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec|q[1-4]|fy\d+|"
    r"zero|one|two|three|four|five|six|seven|eight|nine|ten|hundred|thousand|million|billion|"
    r"annual|annually|monthly|quarterly|weekly|daily|yearly)\b",
    re.IGNORECASE,
)
_COMPARISON_WORDS = re.compile(
    r"\b(?:more|less|greater|fewer|higher|lower|larger|smaller|bigger|exceed|exceeds|exceeded|exceeding|"
    r"above|below|over|under|least|most|equal|equals|same|different|differ|differs|"
    r"increase|increases|increased|increasing|decrease|decreases|decreased|decreasing|"
    r"growth|decline|declines|declined|rise|rose|drop|dropped|"
    r"prior|previous|current|earlier|later|before|after|between|than|compared|versus|vs|"
    r"within|beyond|without|until|unless|except|only|always|never|none|no|not|cannot|"
    r"must|shall|should|may|prohibit|prohibited|prohibits|allow|allows|allowed|"
    r"permit|permits|permitted|require|requires|required|exclude|excludes|excluded)\b",
    re.IGNORECASE,
)


def normalize_claim_text(text: str) -> str:
    return " ".join(text.split()).casefold()


def is_claim_like(text: str) -> bool:
    clean = " ".join(text.split())
    if len(clean) < 25:
        return False
    if _CAPTION_START.match(clean) or clean.endswith(":"):
        return False
    letters = [character for character in clean if character.isalpha()]
    if letters and sum(character.isupper() for character in letters) / len(letters) > 0.8:
        return False
    return bool(_DIGIT_OR_PERCENT_OR_DATE.search(clean) or _COMPARISON_WORDS.search(clean))


def select_claim_segment_indices(segments: Sequence[Any]) -> tuple[list[int], int]:
    """Return indices of unique, non-header/footer claim-like sentence segments and total sentence count."""
    pages_by_norm: dict[str, set[int]] = {}
    sentences_found = 0
    for segment in segments:
        if getattr(segment, "chunk_type", "sentence") != "sentence":
            continue
        sentences_found += 1
        norm = normalize_claim_text(segment.text)
        pages_by_norm.setdefault(norm, set()).add(segment.page_number)

    selected: list[int] = []
    seen_norms: set[str] = set()
    for index, segment in enumerate(segments):
        if getattr(segment, "chunk_type", "sentence") != "sentence":
            continue
        norm = normalize_claim_text(segment.text)
        if len(pages_by_norm.get(norm, ())) >= 3:
            continue
        if not is_claim_like(segment.text):
            continue
        if norm in seen_norms:
            continue
        seen_norms.add(norm)
        selected.append(index)
    return selected, sentences_found


def rank_embedding_neighbors(
    claims: list[CandidateClaim], embeddings: dict[UUID, list[float]], top_k: int
) -> dict[UUID, list[tuple[CandidateClaim, float]]]:
    """Small pure cosine helper used by candidate tests; production retrieval uses pgvector."""
    ranked: dict[UUID, list[tuple[CandidateClaim, float]]] = {}
    for query in claims:
        query_vector = embeddings.get(query.id)
        if not query_vector:
            ranked[query.id] = []
            continue
        neighbors = []
        for candidate in claims:
            vector = embeddings.get(candidate.id)
            if candidate.id == query.id or not vector or len(vector) != len(query_vector):
                continue
            dot = sum(left * right for left, right in zip(query_vector, vector, strict=True))
            left_norm = math.sqrt(sum(value * value for value in query_vector))
            right_norm = math.sqrt(sum(value * value for value in vector))
            similarity = dot / (left_norm * right_norm) if left_norm and right_norm else 0.0
            neighbors.append((candidate, similarity))
        ranked[query.id] = sorted(neighbors, key=lambda pair: pair[1], reverse=True)[:max(0, top_k)]
    return ranked


def generate_candidate_pairs(
    nearest: dict[UUID, list[tuple[CandidateClaim, float]]],
    claims: dict[UUID, CandidateClaim],
    *,
    similarity_threshold: float,
    min_chunk_distance: int,
    max_pairs: int,
    covered_pairs: set[frozenset[UUID]] | None = None,
) -> list[CandidatePair]:
    covered = covered_pairs or set()
    candidates: dict[frozenset[UUID], CandidatePair] = {}
    for query_id, neighbors in nearest.items():
        for neighbor, similarity in neighbors:
            if similarity < similarity_threshold or query_id == neighbor.id:
                continue
            if not is_claim_like(neighbor.text):
                continue
            query = claims.get(query_id)
            if query is None or not is_claim_like(query.text):
                continue
            if query.sentence_id == neighbor.sentence_id:
                continue
            if query.page_number == neighbor.page_number and abs(query.chunk_index - neighbor.chunk_index) < min_chunk_distance:
                continue
            pair_ids = frozenset((query.id, neighbor.id))
            if pair_ids in covered:
                continue
            left, right = sorted(
                (query, neighbor),
                key=lambda claim: (" ".join(claim.text.split()).casefold(), str(claim.id)),
            )
            current = candidates.get(pair_ids)
            if current is None or similarity > current.similarity:
                candidates[pair_ids] = CandidatePair(left, right, similarity)
    ranked = sorted(candidates.values(), key=lambda pair: pair.similarity, reverse=True)
    return ranked[:max(0, max_pairs)]
