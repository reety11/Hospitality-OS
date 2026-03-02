from __future__ import annotations

from ingest.pubs.ranking import (
    PremisesRankingInput,
    TARGET_TYPE_OPERATING_INDEPENDENT,
    TARGET_TYPE_RECENTLY_CLOSED,
    compute_rankings_for_premises,
)


def _scores_by_target(input_row: PremisesRankingInput) -> dict[str, float]:
    rows = compute_rankings_for_premises([input_row])
    return {row.target_type: row.score_total for row in rows}


def test_closed_signals_boost_recently_closed_target() -> None:
    scores = _scores_by_target(
        PremisesRankingInput(
            premises_id="prem-closed",
            premises_status="closed",
            has_company_link=True,
            signals={
                "osm_status": "closed",
                "licence_status": "revoked",
                "company_status": "dissolved",
            },
        )
    )

    assert scores[TARGET_TYPE_RECENTLY_CLOSED] > scores[TARGET_TYPE_OPERATING_INDEPENDENT]


def test_overdue_accounts_boosts_scores_for_motivation() -> None:
    baseline_input = PremisesRankingInput(
        premises_id="prem-open",
        premises_status="unknown",
        has_company_link=True,
        signals={
            "company_status": "active",
            "company_sic_pubs": "true",
        },
    )
    overdue_input = PremisesRankingInput(
        premises_id="prem-open",
        premises_status="unknown",
        has_company_link=True,
        signals={
            "company_status": "active",
            "company_sic_pubs": "true",
            "company_accounts_overdue": "true",
            "company_confirmation_overdue": "true",
        },
    )

    baseline_scores = _scores_by_target(baseline_input)
    overdue_scores = _scores_by_target(overdue_input)

    assert overdue_scores[TARGET_TYPE_RECENTLY_CLOSED] > baseline_scores[TARGET_TYPE_RECENTLY_CLOSED]
    assert overdue_scores[TARGET_TYPE_OPERATING_INDEPENDENT] > baseline_scores[
        TARGET_TYPE_OPERATING_INDEPENDENT
    ]


def test_compute_rankings_includes_components_and_reason_summary() -> None:
    input_row = PremisesRankingInput(
        premises_id="prem-123",
        premises_status="open",
        has_company_link=False,
        signals={
            "osm_status": "open",
            "licence_status": "active",
            "company_accounts_overdue": "true",
        },
    )

    rows = compute_rankings_for_premises([input_row])

    assert len(rows) == 2
    for row in rows:
        assert row.premises_id == "prem-123"
        assert row.reason_summary
        assert row.score_components_json["target_type"] == row.target_type
        assert isinstance(row.score_components_json["components"], list)
        assert row.score_components_json["components"]
