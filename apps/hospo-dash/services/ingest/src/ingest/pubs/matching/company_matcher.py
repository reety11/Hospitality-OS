from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ingest.pubs.matching.llm_matcher import (
    LLMTieBreakRequest,
    LLMTieBreaker,
    TieBreakCandidate,
)

_ACTIVE_COMPANY_STATUSES: frozenset[str] = frozenset({"active"})
_DEFAULT_MIN_MATCH_SCORE = 0.7
_DEFAULT_TIE_DELTA = 0.02


@dataclass(frozen=True)
class CompanyCandidate:
    premises_id: str
    company_number: str
    company_name: str | None
    company_status: str | None
    score: float
    licence_holder_name: str | None
    address_snippet: str | None


@dataclass(frozen=True)
class CompanyMatch:
    premises_id: str
    company_number: str
    company_name: str | None
    company_status: str | None
    match_method: str
    match_score: float
    match_explanation: str


def _is_active_company_status(status: str | None) -> bool:
    if status is None:
        return False
    return status.strip().lower() in _ACTIVE_COMPANY_STATUSES


def _normalize_candidates(candidates: Sequence[CompanyCandidate]) -> list[CompanyCandidate]:
    normalized: list[CompanyCandidate] = []
    for candidate in candidates:
        company_number = candidate.company_number.strip()
        if not company_number:
            continue
        normalized.append(
            CompanyCandidate(
                premises_id=candidate.premises_id,
                company_number=company_number,
                company_name=candidate.company_name,
                company_status=candidate.company_status,
                score=round(float(candidate.score), 6),
                licence_holder_name=candidate.licence_holder_name,
                address_snippet=candidate.address_snippet,
            )
        )
    return normalized


def _sort_candidates(candidates: Sequence[CompanyCandidate]) -> list[CompanyCandidate]:
    return sorted(
        candidates,
        key=lambda candidate: (
            -candidate.score,
            0 if _is_active_company_status(candidate.company_status) else 1,
            candidate.company_number,
        ),
    )


def select_best_company_match(
    candidates: Sequence[CompanyCandidate],
    *,
    min_match_score: float = _DEFAULT_MIN_MATCH_SCORE,
    tie_delta: float = _DEFAULT_TIE_DELTA,
    llm_matching_enabled: bool = False,
    llm_tie_breaker: LLMTieBreaker | None = None,
) -> CompanyMatch | None:
    if not 0 <= min_match_score <= 1:
        raise ValueError("min_match_score must be between 0 and 1")
    if tie_delta < 0:
        raise ValueError("tie_delta must be non-negative")

    normalized_candidates = _normalize_candidates(candidates)
    if not normalized_candidates:
        return None

    ordered = _sort_candidates(normalized_candidates)
    winner = ordered[0]
    if winner.score < min_match_score:
        return None

    tied_candidates = [
        candidate for candidate in ordered if winner.score - candidate.score <= tie_delta
    ]
    if len(tied_candidates) == 1:
        return CompanyMatch(
            premises_id=winner.premises_id,
            company_number=winner.company_number,
            company_name=winner.company_name,
            company_status=winner.company_status,
            match_method="rule_based_threshold",
            match_score=winner.score,
            match_explanation=(
                f"Top candidate score {winner.score:.3f} meets threshold {min_match_score:.3f}."
            ),
        )

    if llm_matching_enabled and llm_tie_breaker is not None:
        request = LLMTieBreakRequest(
            premises_id=winner.premises_id,
            licence_holder_name=winner.licence_holder_name,
            candidates=tuple(
                TieBreakCandidate(
                    company_number=candidate.company_number,
                    company_name=candidate.company_name,
                    company_status=candidate.company_status,
                    score=candidate.score,
                    address_snippet=candidate.address_snippet,
                )
                for candidate in tied_candidates
            ),
        )
        decision = llm_tie_breaker.break_tie(request)
        if decision is not None:
            for candidate in tied_candidates:
                if candidate.company_number == decision.company_number:
                    explanation = decision.explanation.strip()
                    if not explanation:
                        explanation = (
                            f"LLM tie-break selected {candidate.company_number} from tied candidates."
                        )
                    return CompanyMatch(
                        premises_id=candidate.premises_id,
                        company_number=candidate.company_number,
                        company_name=candidate.company_name,
                        company_status=candidate.company_status,
                        match_method="llm_tie_breaker",
                        match_score=candidate.score,
                        match_explanation=explanation,
                    )

    deterministic_winner = min(
        tied_candidates,
        key=lambda candidate: (
            0 if _is_active_company_status(candidate.company_status) else 1,
            candidate.company_number,
        ),
    )
    return CompanyMatch(
        premises_id=deterministic_winner.premises_id,
        company_number=deterministic_winner.company_number,
        company_name=deterministic_winner.company_name,
        company_status=deterministic_winner.company_status,
        match_method="rule_based_tie_break",
        match_score=deterministic_winner.score,
        match_explanation=(
            f"Tie within {tie_delta:.3f}; selected {deterministic_winner.company_number} "
            "by deterministic active-status and company-number ordering."
        ),
    )
