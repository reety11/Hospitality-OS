from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

_ACTIVE_COMPANY_STATUSES: frozenset[str] = frozenset({"active"})


@dataclass(frozen=True)
class TieBreakCandidate:
    company_number: str
    company_name: str | None
    company_status: str | None
    score: float
    address_snippet: str | None


@dataclass(frozen=True)
class LLMTieBreakRequest:
    premises_id: str
    licence_holder_name: str | None
    candidates: tuple[TieBreakCandidate, ...]


@dataclass(frozen=True)
class LLMTieBreakDecision:
    company_number: str
    confidence: float
    explanation: str


class LLMTieBreaker(Protocol):
    def break_tie(self, request: LLMTieBreakRequest) -> LLMTieBreakDecision | None: ...


def _is_active_company_status(status: str | None) -> bool:
    if status is None:
        return False
    return status.strip().lower() in _ACTIVE_COMPANY_STATUSES


class StubLLMTieBreaker:
    """Deterministic stand-in tie breaker used for tests and local runs."""

    def __init__(self, *, preferred_company_number: str | None = None) -> None:
        normalized = None if preferred_company_number is None else preferred_company_number.strip()
        self._preferred_company_number = normalized or None

    def break_tie(self, request: LLMTieBreakRequest) -> LLMTieBreakDecision | None:
        candidates = list(request.candidates)
        if not candidates:
            return None

        if self._preferred_company_number is not None:
            for candidate in candidates:
                if candidate.company_number == self._preferred_company_number:
                    return LLMTieBreakDecision(
                        company_number=candidate.company_number,
                        confidence=round(max(0.5, min(1.0, candidate.score)), 6),
                        explanation=(
                            "stub_llm selected configured preferred company number "
                            f"{candidate.company_number}"
                        ),
                    )

        winner = min(
            candidates,
            key=lambda candidate: (
                -candidate.score,
                0 if _is_active_company_status(candidate.company_status) else 1,
                candidate.company_number,
            ),
        )
        return LLMTieBreakDecision(
            company_number=winner.company_number,
            confidence=round(max(0.5, min(1.0, winner.score)), 6),
            explanation=(
                "stub_llm selected highest-ranked candidate by score/status/number fallback"
            ),
        )
