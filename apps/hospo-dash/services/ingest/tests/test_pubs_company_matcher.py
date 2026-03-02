from __future__ import annotations

from ingest.pubs.matching.company_matcher import (
    CompanyCandidate,
    select_best_company_match,
)
from ingest.pubs.matching.llm_matcher import StubLLMTieBreaker


def _candidate(
    *,
    premises_id: str = "prem-1",
    company_number: str,
    score: float,
    company_name: str | None = None,
    company_status: str | None = "active",
    licence_holder_name: str | None = "King's Arms Ltd",
) -> CompanyCandidate:
    return CompanyCandidate(
        premises_id=premises_id,
        company_number=company_number,
        company_name=company_name,
        company_status=company_status,
        score=score,
        licence_holder_name=licence_holder_name,
        address_snippet=None,
    )


def test_select_best_company_match_high_confidence_deterministic() -> None:
    match = select_best_company_match(
        [
            _candidate(company_number="01234567", company_name="KINGS ARMS LTD", score=0.92),
            _candidate(company_number="09999999", company_name="KINGS ARMS GROUP LTD", score=0.74),
        ],
        min_match_score=0.7,
    )

    assert match is not None
    assert match.company_number == "01234567"
    assert match.match_method == "rule_based_threshold"
    assert match.match_score == 0.92


def test_select_best_company_match_tie_uses_llm_tie_breaker() -> None:
    tie_breaker = StubLLMTieBreaker(preferred_company_number="02222222")
    match = select_best_company_match(
        [
            _candidate(company_number="01111111", company_name="RED LION HOLDINGS LTD", score=0.85),
            _candidate(company_number="02222222", company_name="RED LION TAVERNS LTD", score=0.85),
        ],
        min_match_score=0.7,
        tie_delta=0.02,
        llm_matching_enabled=True,
        llm_tie_breaker=tie_breaker,
    )

    assert match is not None
    assert match.company_number == "02222222"
    assert match.match_method == "llm_tie_breaker"
    assert "stub_llm" in match.match_explanation


def test_select_best_company_match_returns_none_when_below_threshold() -> None:
    match = select_best_company_match(
        [
            _candidate(company_number="03333333", company_name="MAYBE MATCH LTD", score=0.61),
            _candidate(company_number="04444444", company_name="OTHER MATCH LTD", score=0.58),
        ],
        min_match_score=0.7,
    )

    assert match is None
