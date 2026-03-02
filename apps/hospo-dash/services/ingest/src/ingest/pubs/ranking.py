from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

TARGET_TYPE_RECENTLY_CLOSED = "recently_closed"
TARGET_TYPE_OPERATING_INDEPENDENT = "operating_independent"
TARGET_TYPES: tuple[str, str] = (
    TARGET_TYPE_RECENTLY_CLOSED,
    TARGET_TYPE_OPERATING_INDEPENDENT,
)

SCORING_WEIGHTS: dict[str, dict[str, float]] = {
    TARGET_TYPE_RECENTLY_CLOSED: {
        "base": 0.1,
        "osm_closed_or_disused": 0.45,
        "licence_closed": 0.35,
        "premises_status_closed": 0.15,
        "company_accounts_overdue": 0.1,
        "company_confirmation_overdue": 0.08,
        "company_has_charges": 0.06,
        "company_status_dissolved": 0.08,
        "osm_open_penalty": -0.25,
        "licence_open_penalty": -0.2,
        "premises_open_penalty": -0.1,
    },
    TARGET_TYPE_OPERATING_INDEPENDENT: {
        "base": 0.1,
        "osm_open": 0.22,
        "licence_open": 0.22,
        "premises_status_open": 0.15,
        "no_company_link": 0.18,
        "company_status_active": 0.12,
        "company_sic_pubs": 0.12,
        "company_accounts_overdue": 0.08,
        "company_confirmation_overdue": 0.06,
        "company_has_charges": 0.06,
        "closed_signal_penalty": -0.3,
        "company_status_dissolved_penalty": -0.22,
    },
}

_CLOSED_STATUS_VALUES: frozenset[str] = frozenset(
    {
        "cancelled",
        "ceased",
        "closed",
        "disused",
        "expired",
        "inactive",
        "refused",
        "revoked",
        "surrendered",
        "terminated",
    }
)
_OPEN_STATUS_VALUES: frozenset[str] = frozenset(
    {"active", "approved", "current", "granted", "in force", "open", "operating", "valid"}
)
_DISSOLVED_STATUS_VALUES: frozenset[str] = frozenset(
    {"administration", "dissolved", "insolvency", "liquidation"}
)
_TRUTHY_VALUES: frozenset[str] = frozenset({"1", "true", "yes", "y", "on"})


@dataclass(frozen=True)
class PremisesRankingInput:
    premises_id: str
    premises_status: str | None
    signals: Mapping[str, str]
    has_company_link: bool


@dataclass(frozen=True)
class RankingScoreRow:
    premises_id: str
    target_type: str
    score_total: float
    score_components_json: dict[str, Any]
    reason_summary: str


@dataclass(frozen=True)
class _ComponentResult:
    key: str
    label: str
    weight: float
    applied: bool
    evidence: str | None

    @property
    def contribution(self) -> float:
        if not self.applied:
            return 0.0
        return self.weight


def _normalize_text(value: str | None) -> str | None:
    if value is None:
        return None
    text = value.strip().lower()
    return text or None


def _is_truthy(value: str | None) -> bool:
    normalized = _normalize_text(value)
    return normalized in _TRUTHY_VALUES if normalized is not None else False


def _in_set(value: str | None, values: frozenset[str]) -> bool:
    normalized = _normalize_text(value)
    return normalized in values if normalized is not None else False


def _signal(input_row: PremisesRankingInput, signal_type: str) -> str | None:
    raw_value = input_row.signals.get(signal_type)
    if raw_value is None:
        return None
    text = str(raw_value).strip()
    return text or None


def _component(
    *,
    key: str,
    label: str,
    weight: float,
    applied: bool,
    evidence: str | None,
) -> _ComponentResult:
    return _ComponentResult(
        key=key,
        label=label,
        weight=weight,
        applied=applied,
        evidence=evidence,
    )


def _build_reason_summary(components: Sequence[_ComponentResult]) -> str:
    positive = [component for component in components if component.applied and component.contribution > 0]
    positive = sorted(positive, key=lambda component: component.contribution, reverse=True)
    if positive:
        return "; ".join(component.label for component in positive[:3])

    negative = [component for component in components if component.applied and component.contribution < 0]
    negative = sorted(negative, key=lambda component: component.contribution)
    if negative:
        return f"Penalized by {negative[0].label}"

    return "No strong ranking signals."


def _score_from_components(
    *,
    target_type: str,
    base_score: float,
    components: Sequence[_ComponentResult],
) -> tuple[float, dict[str, Any], str]:
    raw_score = base_score + sum(component.contribution for component in components)
    score_total = round(min(1.0, max(0.0, raw_score)), 6)

    payload_components: list[dict[str, Any]] = []
    for component in components:
        payload_components.append(
            {
                "component": component.key,
                "label": component.label,
                "weight": round(component.weight, 6),
                "applied": component.applied,
                "contribution": round(component.contribution, 6),
                "evidence": component.evidence,
            }
        )

    reason_summary = _build_reason_summary(components)
    score_components_json: dict[str, Any] = {
        "version": "v1",
        "target_type": target_type,
        "base_score": round(base_score, 6),
        "raw_score": round(raw_score, 6),
        "score_total": score_total,
        "components": payload_components,
    }
    return score_total, score_components_json, reason_summary


def _score_recently_closed(input_row: PremisesRankingInput) -> tuple[float, dict[str, Any], str]:
    weights = SCORING_WEIGHTS[TARGET_TYPE_RECENTLY_CLOSED]
    osm_status = _signal(input_row, "osm_status")
    licence_status = _signal(input_row, "licence_status")
    premises_status = input_row.premises_status
    company_status = _signal(input_row, "company_status")
    accounts_overdue = _signal(input_row, "company_accounts_overdue")
    confirmation_overdue = _signal(input_row, "company_confirmation_overdue")
    has_charges = _signal(input_row, "company_has_charges")

    components = [
        _component(
            key="osm_closed_or_disused",
            label="OSM tag indicates closed/disused",
            weight=weights["osm_closed_or_disused"],
            applied=_in_set(osm_status, _CLOSED_STATUS_VALUES),
            evidence=f"osm_status={osm_status}" if osm_status else None,
        ),
        _component(
            key="licence_closed",
            label="Licensing status indicates closure",
            weight=weights["licence_closed"],
            applied=_in_set(licence_status, _CLOSED_STATUS_VALUES),
            evidence=f"licence_status={licence_status}" if licence_status else None,
        ),
        _component(
            key="premises_status_closed",
            label="Premises status marked closed",
            weight=weights["premises_status_closed"],
            applied=_in_set(premises_status, _CLOSED_STATUS_VALUES),
            evidence=f"premises.status={premises_status}" if premises_status else None,
        ),
        _component(
            key="company_accounts_overdue",
            label="Company accounts are overdue",
            weight=weights["company_accounts_overdue"],
            applied=_is_truthy(accounts_overdue),
            evidence=f"company_accounts_overdue={accounts_overdue}" if accounts_overdue else None,
        ),
        _component(
            key="company_confirmation_overdue",
            label="Company confirmation is overdue",
            weight=weights["company_confirmation_overdue"],
            applied=_is_truthy(confirmation_overdue),
            evidence=(
                f"company_confirmation_overdue={confirmation_overdue}"
                if confirmation_overdue
                else None
            ),
        ),
        _component(
            key="company_has_charges",
            label="Company has recorded charges",
            weight=weights["company_has_charges"],
            applied=_is_truthy(has_charges),
            evidence=f"company_has_charges={has_charges}" if has_charges else None,
        ),
        _component(
            key="company_status_dissolved",
            label="Linked company is dissolved/insolvent",
            weight=weights["company_status_dissolved"],
            applied=_in_set(company_status, _DISSOLVED_STATUS_VALUES),
            evidence=f"company_status={company_status}" if company_status else None,
        ),
        _component(
            key="osm_open_penalty",
            label="OSM still shows operating/open",
            weight=weights["osm_open_penalty"],
            applied=_in_set(osm_status, _OPEN_STATUS_VALUES),
            evidence=f"osm_status={osm_status}" if osm_status else None,
        ),
        _component(
            key="licence_open_penalty",
            label="Licence still appears active/open",
            weight=weights["licence_open_penalty"],
            applied=_in_set(licence_status, _OPEN_STATUS_VALUES),
            evidence=f"licence_status={licence_status}" if licence_status else None,
        ),
        _component(
            key="premises_open_penalty",
            label="Premises status marked open",
            weight=weights["premises_open_penalty"],
            applied=_in_set(premises_status, _OPEN_STATUS_VALUES),
            evidence=f"premises.status={premises_status}" if premises_status else None,
        ),
    ]

    return _score_from_components(
        target_type=TARGET_TYPE_RECENTLY_CLOSED,
        base_score=weights["base"],
        components=components,
    )


def _score_operating_independent(input_row: PremisesRankingInput) -> tuple[float, dict[str, Any], str]:
    weights = SCORING_WEIGHTS[TARGET_TYPE_OPERATING_INDEPENDENT]
    osm_status = _signal(input_row, "osm_status")
    licence_status = _signal(input_row, "licence_status")
    premises_status = input_row.premises_status
    company_status = _signal(input_row, "company_status")
    company_sic_pubs = _signal(input_row, "company_sic_pubs")
    accounts_overdue = _signal(input_row, "company_accounts_overdue")
    confirmation_overdue = _signal(input_row, "company_confirmation_overdue")
    has_charges = _signal(input_row, "company_has_charges")

    closed_signal_present = _in_set(osm_status, _CLOSED_STATUS_VALUES) or _in_set(
        licence_status, _CLOSED_STATUS_VALUES
    )

    components = [
        _component(
            key="osm_open",
            label="OSM tag indicates still open",
            weight=weights["osm_open"],
            applied=_in_set(osm_status, _OPEN_STATUS_VALUES),
            evidence=f"osm_status={osm_status}" if osm_status else None,
        ),
        _component(
            key="licence_open",
            label="Licensing status indicates active",
            weight=weights["licence_open"],
            applied=_in_set(licence_status, _OPEN_STATUS_VALUES),
            evidence=f"licence_status={licence_status}" if licence_status else None,
        ),
        _component(
            key="premises_status_open",
            label="Premises status marked open",
            weight=weights["premises_status_open"],
            applied=_in_set(premises_status, _OPEN_STATUS_VALUES),
            evidence=f"premises.status={premises_status}" if premises_status else None,
        ),
        _component(
            key="no_company_link",
            label="No linked company (likely independent)",
            weight=weights["no_company_link"],
            applied=not input_row.has_company_link,
            evidence="pubs_premises_company_links missing" if not input_row.has_company_link else None,
        ),
        _component(
            key="company_status_active",
            label="Linked company is active",
            weight=weights["company_status_active"],
            applied=_in_set(company_status, frozenset({"active"})),
            evidence=f"company_status={company_status}" if company_status else None,
        ),
        _component(
            key="company_sic_pubs",
            label="Company SIC includes pub activity",
            weight=weights["company_sic_pubs"],
            applied=_is_truthy(company_sic_pubs),
            evidence=f"company_sic_pubs={company_sic_pubs}" if company_sic_pubs else None,
        ),
        _component(
            key="company_accounts_overdue",
            label="Company accounts overdue (motivation signal)",
            weight=weights["company_accounts_overdue"],
            applied=_is_truthy(accounts_overdue),
            evidence=f"company_accounts_overdue={accounts_overdue}" if accounts_overdue else None,
        ),
        _component(
            key="company_confirmation_overdue",
            label="Company confirmation overdue (motivation signal)",
            weight=weights["company_confirmation_overdue"],
            applied=_is_truthy(confirmation_overdue),
            evidence=(
                f"company_confirmation_overdue={confirmation_overdue}"
                if confirmation_overdue
                else None
            ),
        ),
        _component(
            key="company_has_charges",
            label="Company has charges (motivation signal)",
            weight=weights["company_has_charges"],
            applied=_is_truthy(has_charges),
            evidence=f"company_has_charges={has_charges}" if has_charges else None,
        ),
        _component(
            key="closed_signal_penalty",
            label="Closed signal conflicts with operating target",
            weight=weights["closed_signal_penalty"],
            applied=closed_signal_present,
            evidence="closed source signal present" if closed_signal_present else None,
        ),
        _component(
            key="company_status_dissolved_penalty",
            label="Company status is dissolved",
            weight=weights["company_status_dissolved_penalty"],
            applied=_in_set(company_status, _DISSOLVED_STATUS_VALUES),
            evidence=f"company_status={company_status}" if company_status else None,
        ),
    ]

    return _score_from_components(
        target_type=TARGET_TYPE_OPERATING_INDEPENDENT,
        base_score=weights["base"],
        components=components,
    )


def compute_rankings_for_premises(
    premises_rows: Sequence[PremisesRankingInput],
) -> list[RankingScoreRow]:
    rows: list[RankingScoreRow] = []
    for input_row in premises_rows:
        recently_closed = _score_recently_closed(input_row)
        operating_independent = _score_operating_independent(input_row)

        rows.append(
            RankingScoreRow(
                premises_id=input_row.premises_id,
                target_type=TARGET_TYPE_RECENTLY_CLOSED,
                score_total=recently_closed[0],
                score_components_json=recently_closed[1],
                reason_summary=recently_closed[2],
            )
        )
        rows.append(
            RankingScoreRow(
                premises_id=input_row.premises_id,
                target_type=TARGET_TYPE_OPERATING_INDEPENDENT,
                score_total=operating_independent[0],
                score_components_json=operating_independent[1],
                reason_summary=operating_independent[2],
            )
        )

    return rows
