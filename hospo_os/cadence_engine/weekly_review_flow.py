from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping
from uuid import NAMESPACE_URL, uuid4, uuid5
from zoneinfo import ZoneInfo

from hospo_os.action_hub.config import get_effective_config
from hospo_os.auth.identity import IdentityStore, UnboundUserError, UserBinding
from hospo_os.cadence_engine.config import get_effective_cadence_config
from hospo_os.cadence_engine.forecasting import (
    ForecastActualsStore,
    ForecastVersion,
    ForecastVersionStore,
)
from hospo_os.cadence_engine.shift_report_prompter import (
    CadencePromptLogStore,
    CadencePromptRecord,
)
from hospo_os.event_log import EventLogEntry, EventLogStore
from hospo_os.telegram.client import TelegramClient

PROMPT_TYPE = "weekly_review.prompt"
PROMPT_CHANNEL = "telegram_dm"
REVIEW_STATUS_SUBMITTED = "submitted"

DAY_INDEX = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


@dataclass(frozen=True)
class WeeklyReviewModuleTemplate:
    module_id: str
    title: str
    question: str
    response_type: str
    allow_attachments: bool = True


WEEKLY_REVIEW_MODULES: tuple[WeeklyReviewModuleTemplate, ...] = (
    WeeklyReviewModuleTemplate(
        module_id="big_wins",
        title="Big wins",
        question="Big wins: what went especially well this week?",
        response_type="text",
    ),
    WeeklyReviewModuleTemplate(
        module_id="big_issues",
        title="Big issues",
        question="Big issues: what problems or risks stood out?",
        response_type="text",
    ),
    WeeklyReviewModuleTemplate(
        module_id="variance_drivers",
        title="Drivers of major variances",
        question="Drivers of major variances: what drove the biggest deltas?",
        response_type="text",
    ),
    WeeklyReviewModuleTemplate(
        module_id="followups_actions",
        title="Follow Ups / Actions",
        question="Follow Ups / Actions (mandatory): list action items, one per line.",
        response_type="actions",
    ),
)


@dataclass(frozen=True)
class WeeklyReviewSnapshot:
    week_start_date: date
    week_end_date: date
    covers: int | None
    sales_gbp: float | None
    sph: float | None
    labour_target_pct: float | None
    labour_cost_proxy_gbp: float | None
    forecast_covers: int | None
    forecast_sales_gbp: float | None
    forecast_sph: float | None
    forecast_version_id: str | None
    variance: Mapping[str, Any] | None
    actuals_count: int
    generated_at: datetime

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "week_start_date": self.week_start_date.isoformat(),
            "week_end_date": self.week_end_date.isoformat(),
            "covers_actual": self.covers,
            "sales_actual_gbp": self.sales_gbp,
            "sph_actual": self.sph,
            "labour_target_pct": self.labour_target_pct,
            "labour_proxy_gbp": self.labour_cost_proxy_gbp,
            "forecast_covers": self.forecast_covers,
            "forecast_sales_gbp": self.forecast_sales_gbp,
            "forecast_sph": self.forecast_sph,
            "forecast_version_id": self.forecast_version_id,
            "actuals_count": self.actuals_count,
            "generated_at": self.generated_at.isoformat(),
        }
        if self.variance:
            payload["variance"] = dict(self.variance)
        return payload


@dataclass(frozen=True)
class WeeklyReviewVersion:
    tenant_id: str
    weekly_review_version_id: str
    site_id: str
    week_start_date: date
    status: str
    created_at: datetime
    created_by_user_id: str
    submitted_at: datetime
    snapshot_json: Mapping[str, Any]
    commentary_json: Mapping[str, Any]
    followups_text: str | None
    evidence_bundle_json: Mapping[str, Any]


class WeeklyReviewVersionStore:
    def create(self, version: WeeklyReviewVersion) -> WeeklyReviewVersion:
        raise NotImplementedError

    def get(self, tenant_id: str, weekly_review_version_id: str) -> WeeklyReviewVersion | None:
        raise NotImplementedError

    def list_all(self) -> list[WeeklyReviewVersion]:
        raise NotImplementedError


class InMemoryWeeklyReviewVersionStore(WeeklyReviewVersionStore):
    def __init__(self) -> None:
        self._versions: dict[tuple[str, str], WeeklyReviewVersion] = {}

    def create(self, version: WeeklyReviewVersion) -> WeeklyReviewVersion:
        key = (version.tenant_id, version.weekly_review_version_id)
        if key in self._versions:
            return self._versions[key]
        self._versions[key] = version
        return version

    def get(self, tenant_id: str, weekly_review_version_id: str) -> WeeklyReviewVersion | None:
        return self._versions.get((tenant_id, weekly_review_version_id))

    def list_all(self) -> list[WeeklyReviewVersion]:
        return list(self._versions.values())


@dataclass(frozen=True)
class WeeklyReviewSession:
    tenant_id: str
    actor_id: str
    site_id: str
    week_start_date: date
    state: str
    started_at: datetime
    module_index: int
    module_answers_json: Mapping[str, Any]
    snapshot_json: Mapping[str, Any]


class WeeklyReviewSessionStore:
    def start(self, session: WeeklyReviewSession) -> WeeklyReviewSession:
        raise NotImplementedError

    def peek(self, tenant_id: str, actor_id: str) -> WeeklyReviewSession | None:
        raise NotImplementedError

    def update(self, session: WeeklyReviewSession) -> WeeklyReviewSession:
        raise NotImplementedError

    def consume(self, tenant_id: str, actor_id: str) -> WeeklyReviewSession | None:
        raise NotImplementedError


class InMemoryWeeklyReviewSessionStore(WeeklyReviewSessionStore):
    def __init__(self) -> None:
        self._sessions: dict[tuple[str, str], WeeklyReviewSession] = {}

    def start(self, session: WeeklyReviewSession) -> WeeklyReviewSession:
        key = (session.tenant_id, session.actor_id)
        self._sessions[key] = session
        return session

    def peek(self, tenant_id: str, actor_id: str) -> WeeklyReviewSession | None:
        return self._sessions.get((tenant_id, actor_id))

    def update(self, session: WeeklyReviewSession) -> WeeklyReviewSession:
        key = (session.tenant_id, session.actor_id)
        self._sessions[key] = session
        return session

    def consume(self, tenant_id: str, actor_id: str) -> WeeklyReviewSession | None:
        return self._sessions.pop((tenant_id, actor_id), None)


class WeeklyReviewFlowService:
    def __init__(
        self,
        *,
        version_store: WeeklyReviewVersionStore,
        session_store: WeeklyReviewSessionStore,
        actuals_store: ForecastActualsStore,
        forecast_version_store: ForecastVersionStore,
        identity_store: IdentityStore,
        telegram_client: TelegramClient | None,
        event_store: EventLogStore | None = None,
        cadence_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
        effective_config_provider: Callable[[str, str], Mapping[str, Any]] | None = None,
    ) -> None:
        self._version_store = version_store
        self._session_store = session_store
        self._actuals_store = actuals_store
        self._forecast_version_store = forecast_version_store
        self._identity_store = identity_store
        self._telegram = telegram_client
        self._event_store = event_store
        self._cadence_config_provider = cadence_config_provider or get_effective_cadence_config
        self._effective_config_provider = effective_config_provider or get_effective_config

    def start_manual_review(
        self,
        *,
        tenant_id: str,
        site_id: str | None,
        actor_id: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        try:
            binding = self._require_binding(tenant_id, actor_id)
        except ValueError:
            return {"status": "denied", "reason": "unbound_user"}
        resolved_site_id = self._resolve_site_id(binding, site_id)
        if not resolved_site_id:
            return {"status": "denied", "reason": "missing_site"}
        cadence_config = self._safe_cadence_config(tenant_id, resolved_site_id)
        if not _weekly_review_enabled(cadence_config):
            return {"status": "disabled"}
        reviewer_roles = _reviewer_roles(cadence_config)
        if reviewer_roles and not _binding_has_roles(binding, reviewer_roles):
            return {"status": "denied", "reason": "role_not_allowed"}
        now_utc = now or datetime.now(timezone.utc)
        week_start = _previous_week_start(self._local_date(tenant_id, resolved_site_id, now_utc))
        return self._prompt_reviewer(
            tenant_id=tenant_id,
            site_id=resolved_site_id,
            reviewer=binding,
            week_start_date=week_start,
            now=now_utc,
            prompt_log_store=None,
            source="manual",
        )

    def handle_dm_message(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        site_id: str | None,
        text: str | None,
        attachment_gcs_uris: Iterable[str] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        session = self._session_store.peek(tenant_id, actor_id)
        if not session:
            return None
        if text is None:
            return {"status": "ignored", "reason": "missing_text"}
        templates = WEEKLY_REVIEW_MODULES
        if session.module_index >= len(templates):
            return {"status": "ignored", "reason": "completed"}

        try:
            template = templates[session.module_index]
            response_text = text.strip()
            now_utc = now or datetime.now(timezone.utc)
            answer = {
                "module_id": template.module_id,
                "title": template.title,
                "response_type": template.response_type,
                "response_text": response_text,
                "attachments": list(attachment_gcs_uris or [])
                if template.allow_attachments
                else [],
                "entered_at": now_utc.isoformat(),
            }
            if template.response_type == "actions":
                answer["bullets"] = _parse_followup_bullets(response_text)

            updated_answers = _normalise_module_answers(session.module_answers_json)
            updated_answers[template.module_id] = answer
            is_final_module = session.module_index + 1 >= len(templates)

            if is_final_module:
                version = self._submit_review(
                    tenant_id=tenant_id,
                    site_id=session.site_id,
                    reviewer_id=actor_id,
                    week_start_date=session.week_start_date,
                    snapshot_json=session.snapshot_json,
                    commentary_json=updated_answers,
                    now=now_utc,
                )
                self._session_store.consume(tenant_id, actor_id)
                self._send_dm(
                    actor_id,
                    (
                        "Weekly review submitted. Thank you! "
                        f"Version: {version.weekly_review_version_id}"
                    ),
                )
                return {
                    "status": "submitted",
                    "weekly_review_version_id": version.weekly_review_version_id,
                }

            updated_session = replace(
                session,
                module_index=session.module_index + 1,
                module_answers_json=updated_answers,
            )
            self._session_store.update(updated_session)
            next_template = templates[updated_session.module_index]
            self._send_dm(actor_id, next_template.question)
            return {
                "status": "next_module",
                "module_id": next_template.module_id,
                "module_index": updated_session.module_index,
            }
        except Exception:
            self._send_dm(
                actor_id,
                "Weekly review failed to record. Please resend your last response.",
            )
            return {"status": "error"}

    def prompt_due_reviews(
        self,
        *,
        tenant_id: str,
        site_id: str,
        prompt_log_store: CadencePromptLogStore | None,
        now: datetime | None = None,
        prompt_window_mins: int = 15,
    ) -> list[CadencePromptRecord]:
        cadence_config = self._safe_cadence_config(tenant_id, site_id)
        if not _weekly_review_enabled(cadence_config):
            return []
        effective_config = self._safe_effective_config(tenant_id, site_id)
        tz = _resolve_timezone(effective_config)
        schedule = _weekly_review_schedule(cadence_config)
        prompt_time = _parse_time(schedule.get("time_local"), time(9, 0))
        prompt_day = DAY_INDEX.get(str(schedule.get("day_of_week", "mon")).lower(), 0)
        now_utc = now or datetime.now(timezone.utc)
        now_local = now_utc.astimezone(tz)
        if now_local.weekday() != prompt_day:
            return []
        prompt_dt = datetime.combine(now_local.date(), prompt_time, tzinfo=tz)
        window = timedelta(minutes=max(prompt_window_mins, 1))
        if now_local < prompt_dt or now_local >= prompt_dt + window:
            return []

        reviewer_roles = _reviewer_roles(cadence_config)
        reviewers = self._resolve_reviewers(tenant_id, site_id, reviewer_roles)
        if not reviewers:
            return []

        week_start = _previous_week_start(now_local.date())
        deliveries: list[CadencePromptRecord] = []
        for reviewer in reviewers:
            result = self._prompt_reviewer(
                tenant_id=tenant_id,
                site_id=site_id,
                reviewer=reviewer,
                week_start_date=week_start,
                now=now_utc,
                prompt_log_store=prompt_log_store,
                source="schedule",
            )
            record = result.get("prompt_record")
            if isinstance(record, CadencePromptRecord):
                deliveries.append(record)
        return deliveries

    def _prompt_reviewer(
        self,
        *,
        tenant_id: str,
        site_id: str,
        reviewer: UserBinding,
        week_start_date: date,
        now: datetime,
        prompt_log_store: CadencePromptLogStore | None,
        source: str,
    ) -> dict[str, Any]:
        existing = self._session_store.peek(tenant_id, reviewer.telegram_user_id)
        if existing and existing.week_start_date == week_start_date:
            return {"status": "already_active"}
        if prompt_log_store:
            existing_prompt = prompt_log_store.find_by_related_record(
                tenant_id,
                _prompt_related_record_id(
                    site_id=site_id,
                    week_start_date=week_start_date,
                    reviewer_id=reviewer.telegram_user_id,
                ),
                PROMPT_TYPE,
            )
            if existing_prompt:
                return {"status": "already_prompted"}
        try:
            snapshot = compute_weekly_review_snapshot(
                tenant_id=tenant_id,
                site_id=site_id,
                week_start_date=week_start_date,
                actuals_store=self._actuals_store,
                forecast_version_store=self._forecast_version_store,
                cadence_config=self._safe_cadence_config(tenant_id, site_id),
                now=now,
            )
            snapshot_json = snapshot.as_dict()
            session = WeeklyReviewSession(
                tenant_id=tenant_id,
                actor_id=reviewer.telegram_user_id,
                site_id=site_id,
                week_start_date=week_start_date,
                state="in_progress",
                started_at=now,
                module_index=0,
                module_answers_json={},
                snapshot_json=snapshot_json,
            )
            self._session_store.start(session)
            prompt_text = _build_prompt_text(snapshot, WEEKLY_REVIEW_MODULES[0])
            prompt_record = None
            if self._telegram:
                try:
                    outbound = self._telegram.send_message(
                        chat_id=reviewer.telegram_user_id,
                        text=prompt_text,
                    )
                except Exception:
                    self._session_store.consume(tenant_id, reviewer.telegram_user_id)
                    return {"status": "error", "reason": "send_failed"}
                if prompt_log_store:
                    prompt_record = CadencePromptRecord(
                        tenant_id=tenant_id,
                        prompt_id=str(uuid4()),
                        site_id=site_id,
                        prompt_type=PROMPT_TYPE,
                        channel=PROMPT_CHANNEL,
                        sent_at=now,
                        provider_message_id=outbound.message_id,
                        related_record_id=_prompt_related_record_id(
                            site_id=site_id,
                            week_start_date=week_start_date,
                            reviewer_id=reviewer.telegram_user_id,
                        ),
                        payload_json={
                            "week_start_date": week_start_date.isoformat(),
                            "reviewer_id": reviewer.telegram_user_id,
                            "source": source,
                            "timezone": _resolve_timezone(
                                self._safe_effective_config(tenant_id, site_id)
                            ).key,
                        },
                    )
                    prompt_log_store.create(prompt_record)
            return {
                "status": "prompted",
                "reviewer_id": reviewer.telegram_user_id,
                "week_start_date": week_start_date.isoformat(),
                "prompt_record": prompt_record,
            }
        except Exception:
            self._session_store.consume(tenant_id, reviewer.telegram_user_id)
            return {"status": "error"}

    def _submit_review(
        self,
        *,
        tenant_id: str,
        site_id: str,
        reviewer_id: str,
        week_start_date: date,
        snapshot_json: Mapping[str, Any],
        commentary_json: Mapping[str, Any],
        now: datetime,
    ) -> WeeklyReviewVersion:
        binding = self._require_binding(tenant_id, reviewer_id)
        followups_text = _extract_followups_text(commentary_json)
        evidence_bundle = _build_evidence_bundle(commentary_json, now)
        version = WeeklyReviewVersion(
            tenant_id=tenant_id,
            weekly_review_version_id=str(uuid4()),
            site_id=site_id,
            week_start_date=week_start_date,
            status=REVIEW_STATUS_SUBMITTED,
            created_at=now,
            created_by_user_id=binding.hospo_user_id,
            submitted_at=now,
            snapshot_json=snapshot_json,
            commentary_json=commentary_json,
            followups_text=followups_text,
            evidence_bundle_json=evidence_bundle,
        )
        self._version_store.create(version)
        self._emit_weekly_review_event(
            version=version,
            commentary_json=commentary_json,
            now=now,
        )
        return version

    def _emit_weekly_review_event(
        self,
        *,
        version: WeeklyReviewVersion,
        commentary_json: Mapping[str, Any],
        now: datetime,
    ) -> None:
        if not self._event_store:
            return
        followups = _extract_followups(commentary_json, version.weekly_review_version_id)
        payload: dict[str, Any] = {
            "schema": "hospo_os.shift_report_followups_envelope.v0_1",
            "source_type": "weekly_review",
            "source_id": version.weekly_review_version_id,
            "weekly_review_version_id": version.weekly_review_version_id,
            "site_id": version.site_id,
            "period": {
                "service_date": None,
                "service_name": None,
                "week_start_date": version.week_start_date.isoformat(),
            },
            "followups": followups,
            "context": {
                "snapshot": dict(version.snapshot_json),
            },
            "to_agent": "action_hub",
        }
        event = EventLogEntry(
            event_id=str(uuid4()),
            event_type="weekly_review.submitted",
            occurred_at=now,
            received_at=now,
            tenant_id=version.tenant_id,
            site_id=version.site_id,
            source_system="cadence_engine",
            source_record_id=version.weekly_review_version_id,
            correlation_id=version.weekly_review_version_id,
            idempotency_key=f"weekly_review.submitted:{version.weekly_review_version_id}",
            payload=payload,
        )
        self._event_store.record(event)

    def _resolve_reviewers(
        self,
        tenant_id: str,
        site_id: str,
        roles: Iterable[str],
    ) -> list[UserBinding]:
        reviewers: dict[str, UserBinding] = {}
        for role in roles:
            for binding in self._identity_store.find_all_by_role(
                tenant_id=tenant_id,
                role=role,
                site_id=site_id,
            ):
                reviewers[binding.telegram_user_id] = binding
        return list(reviewers.values())

    def _require_binding(self, tenant_id: str, actor_id: str) -> UserBinding:
        try:
            return self._identity_store.require_binding(tenant_id, actor_id)
        except UnboundUserError as exc:
            raise ValueError("User is not onboarded") from exc

    def _resolve_site_id(self, binding: UserBinding, site_id: str | None) -> str | None:
        if site_id:
            return site_id
        if binding.site_ids:
            return binding.site_ids[0]
        return None

    def _send_dm(self, actor_id: str, text: str) -> None:
        if not self._telegram:
            return
        try:
            self._telegram.send_message(chat_id=str(actor_id), text=text)
        except Exception:
            return

    def _safe_cadence_config(self, tenant_id: str, site_id: str) -> Mapping[str, Any]:
        try:
            return self._cadence_config_provider(tenant_id, site_id) or {}
        except Exception:
            return {}

    def _safe_effective_config(self, tenant_id: str, site_id: str) -> Mapping[str, Any]:
        try:
            return self._effective_config_provider(tenant_id, site_id) or {}
        except Exception:
            return {}

    def _local_date(self, tenant_id: str, site_id: str, now: datetime) -> date:
        config = self._safe_effective_config(tenant_id, site_id)
        tz = _resolve_timezone(config)
        return now.astimezone(tz).date()


def compute_weekly_review_snapshot(
    *,
    tenant_id: str,
    site_id: str,
    week_start_date: date,
    actuals_store: ForecastActualsStore,
    forecast_version_store: ForecastVersionStore,
    cadence_config: Mapping[str, Any],
    now: datetime | None = None,
) -> WeeklyReviewSnapshot:
    week_end_date = week_start_date + timedelta(days=6)
    actuals = [
        actual
        for actual in actuals_store.list_for_site(tenant_id, site_id)
        if week_start_date <= actual.service_date <= week_end_date and not actual.closed
    ]
    covers_total = _sum_int([actual.covers for actual in actuals])
    sales_total = _sum_float([actual.sales_gbp for actual in actuals])
    sph_total = _ratio(sales_total, covers_total)

    labour_target_pct = _labour_target_pct(cadence_config)
    labour_proxy = _scale(sales_total, labour_target_pct)

    version = _latest_forecast_version(
        versions=forecast_version_store.list_all(),
        tenant_id=tenant_id,
        site_id=site_id,
        week_start_date=week_start_date,
    )
    forecast_covers, forecast_sales, forecast_sph = _forecast_totals(version, week_start_date)

    variance = _variance_summary(
        covers_actual=covers_total,
        sales_actual=sales_total,
        sph_actual=sph_total,
        covers_forecast=forecast_covers,
        sales_forecast=forecast_sales,
        sph_forecast=forecast_sph,
    )
    generated_at = now or datetime.now(timezone.utc)
    return WeeklyReviewSnapshot(
        week_start_date=week_start_date,
        week_end_date=week_end_date,
        covers=covers_total,
        sales_gbp=sales_total,
        sph=sph_total,
        labour_target_pct=labour_target_pct,
        labour_cost_proxy_gbp=labour_proxy,
        forecast_covers=forecast_covers,
        forecast_sales_gbp=forecast_sales,
        forecast_sph=forecast_sph,
        forecast_version_id=version.forecast_version_id if version else None,
        variance=variance,
        actuals_count=len(actuals),
        generated_at=generated_at,
    )


def _weekly_review_enabled(config: Mapping[str, Any]) -> bool:
    if config.get("enabled") is False:
        return False
    weekly_review = config.get("weekly_review") if isinstance(config, Mapping) else None
    if isinstance(weekly_review, Mapping) and weekly_review.get("enabled") is False:
        return False
    return True


def _weekly_review_schedule(config: Mapping[str, Any]) -> Mapping[str, Any]:
    weekly_review = config.get("weekly_review") if isinstance(config, Mapping) else None
    schedule = weekly_review.get("schedule") if isinstance(weekly_review, Mapping) else None
    return schedule if isinstance(schedule, Mapping) else {}


def _reviewer_roles(config: Mapping[str, Any]) -> list[str]:
    weekly_review = config.get("weekly_review") if isinstance(config, Mapping) else None
    roles = weekly_review.get("reviewer_roles") if isinstance(weekly_review, Mapping) else None
    if not isinstance(roles, list):
        return []
    return [str(role) for role in roles if isinstance(role, str) and role.strip()]


def _binding_has_roles(binding: UserBinding, roles: Iterable[str]) -> bool:
    allowed = {role.strip().lower() for role in roles}
    return any(role.strip().lower() in allowed for role in binding.roles)


def _previous_week_start(local_date: date) -> date:
    current_week_start = _week_start(local_date)
    return current_week_start - timedelta(days=7)


def _week_start(local_date: date) -> date:
    return local_date - timedelta(days=local_date.weekday())


def _parse_time(value: Any, default: time) -> time:
    if isinstance(value, time):
        return value
    if isinstance(value, str):
        try:
            return time.fromisoformat(value)
        except ValueError:
            return default
    return default


def _resolve_timezone(config: Mapping[str, Any]) -> ZoneInfo:
    tz_name = config.get("timezone") if isinstance(config, Mapping) else None
    if not tz_name:
        return ZoneInfo("UTC")
    try:
        return ZoneInfo(str(tz_name))
    except Exception:
        return ZoneInfo("UTC")


def _labour_target_pct(config: Mapping[str, Any]) -> float | None:
    forecasting = config.get("forecasting") if isinstance(config, Mapping) else None
    targets = forecasting.get("targets") if isinstance(forecasting, Mapping) else None
    value = targets.get("labour_target_pct_of_sales") if isinstance(targets, Mapping) else None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _sum_int(values: Iterable[int | None]) -> int | None:
    total = 0
    has_value = False
    for value in values:
        if value is None:
            continue
        total += int(value)
        has_value = True
    return total if has_value else None


def _sum_float(values: Iterable[float | None]) -> float | None:
    total = 0.0
    has_value = False
    for value in values:
        if value is None:
            continue
        total += float(value)
        has_value = True
    return round(total, 2) if has_value else None


def _ratio(numerator: float | None, denominator: int | None) -> float | None:
    if numerator is None or denominator is None or denominator == 0:
        return None
    return round(float(numerator) / float(denominator), 2)


def _scale(value: float | None, factor: float | None) -> float | None:
    if value is None or factor is None:
        return None
    return round(value * factor, 2)


def _latest_forecast_version(
    *,
    versions: Iterable[ForecastVersion],
    tenant_id: str,
    site_id: str,
    week_start_date: date,
) -> ForecastVersion | None:
    candidates = [
        version
        for version in versions
        if version.tenant_id == tenant_id
        and version.site_id == site_id
        and version.week_start_date == week_start_date
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda version: version.submitted_at, reverse=True)
    return candidates[0]


def _forecast_totals(
    version: ForecastVersion | None,
    week_start_date: date,
) -> tuple[int | None, float | None, float | None]:
    if not version:
        return None, None, None
    payload = version.payload_json
    line_items = payload.get("line_items") if isinstance(payload, Mapping) else None
    if not isinstance(line_items, list):
        return None, None, None
    week_end = week_start_date + timedelta(days=6)
    covers: list[int | None] = []
    sales: list[float | None] = []
    for item in line_items:
        if not isinstance(item, Mapping):
            continue
        service_date = _parse_date(item.get("service_date"))
        if not service_date or not (week_start_date <= service_date <= week_end):
            continue
        covers.append(_int(item.get("covers")))
        sales.append(_float(item.get("sales_gbp")))
    total_covers = _sum_int(covers)
    total_sales = _sum_float(sales)
    total_sph = _ratio(total_sales, total_covers)
    return total_covers, total_sales, total_sph


def _variance_summary(
    *,
    covers_actual: int | None,
    sales_actual: float | None,
    sph_actual: float | None,
    covers_forecast: int | None,
    sales_forecast: float | None,
    sph_forecast: float | None,
) -> Mapping[str, Any] | None:
    if (
        covers_actual is None
        or sales_actual is None
        or covers_forecast is None
        or sales_forecast is None
    ):
        return None
    covers_delta = covers_actual - covers_forecast
    sales_delta = round(sales_actual - sales_forecast, 2)
    sph_delta = (
        None if sph_actual is None or sph_forecast is None else round(sph_actual - sph_forecast, 2)
    )
    return {
        "covers_delta": covers_delta,
        "covers_delta_pct": _delta_pct(covers_delta, covers_forecast),
        "sales_delta": sales_delta,
        "sales_delta_pct": _delta_pct(sales_delta, sales_forecast),
        "sph_delta": sph_delta,
        "sph_delta_pct": _delta_pct(sph_delta, sph_forecast) if sph_delta is not None else None,
    }


def _delta_pct(delta: float | int | None, baseline: float | int | None) -> float | None:
    if delta is None or baseline in (None, 0):
        return None
    return round(float(delta) / float(baseline), 3)


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value)
    return None


def _float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _parse_followup_bullets(text: str) -> list[str]:
    lines: list[str] = []
    for raw_line in text.splitlines():
        cleaned = raw_line.strip()
        if not cleaned:
            continue
        if cleaned.startswith("-") or cleaned.startswith("*"):
            cleaned = cleaned[1:].strip()
        if cleaned:
            lines.append(cleaned)
    return lines


def _build_prompt_text(snapshot: WeeklyReviewSnapshot, module: WeeklyReviewModuleTemplate) -> str:
    header = (
        "Weekly review — week starting "
        f"{snapshot.week_start_date.isoformat()} (ending {snapshot.week_end_date.isoformat()})."
    )
    lines = [
        header,
        "Snapshot metrics:",
        f"Sales (GBP): {_metric_value_or_pending(snapshot.sales_gbp)}",
        f"Covers: {_metric_value_or_pending(snapshot.covers)}",
        f"SPH: {_metric_value_or_pending(snapshot.sph)}",
        f"Labour proxy (GBP): {_metric_value_or_pending(snapshot.labour_cost_proxy_gbp)}",
        f"Forecast variance: {_variance_summary_text(snapshot.variance)}",
        "",
        module.question,
    ]
    return "\n".join(lines)


def _variance_summary_text(variance: Mapping[str, Any] | None) -> str:
    if not variance:
        return "pending"
    covers = variance.get("covers_delta")
    covers_pct = variance.get("covers_delta_pct")
    sales = variance.get("sales_delta")
    sales_pct = variance.get("sales_delta_pct")
    sph = variance.get("sph_delta")
    sph_pct = variance.get("sph_delta_pct")
    parts = []
    if covers is not None:
        parts.append(f"covers {covers} ({_format_pct(covers_pct)})")
    if sales is not None:
        parts.append(f"sales {sales} ({_format_pct(sales_pct)})")
    if sph is not None:
        parts.append(f"sph {sph} ({_format_pct(sph_pct)})")
    return "; ".join(parts) if parts else "pending"


def _format_pct(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{round(value * 100, 1)}%"


def _metric_value_or_pending(value: Any) -> str:
    if value is None:
        return "pending"
    return str(value)


def _normalise_module_answers(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        return {str(k): dict(v) if isinstance(v, Mapping) else v for k, v in payload.items()}
    return {}


def _extract_followups_text(commentary_json: Mapping[str, Any]) -> str | None:
    answer = (
        commentary_json.get("followups_actions") if isinstance(commentary_json, Mapping) else None
    )
    if not isinstance(answer, Mapping):
        return None
    text = answer.get("response_text")
    if isinstance(text, str) and text.strip():
        return text.strip()
    return None


def _extract_followups(
    commentary_json: Mapping[str, Any],
    weekly_review_version_id: str,
) -> list[dict[str, Any]]:
    answer = (
        commentary_json.get("followups_actions") if isinstance(commentary_json, Mapping) else None
    )
    if not isinstance(answer, Mapping):
        return []
    bullets = answer.get("bullets")
    if not isinstance(bullets, list):
        bullets = _parse_followup_bullets(str(answer.get("response_text") or ""))
    attachments = _build_followup_attachments(answer)
    created_at = answer.get("entered_at")
    followups: list[dict[str, Any]] = []
    for index, bullet in enumerate(bullets):
        if not isinstance(bullet, str):
            continue
        cleaned = bullet.strip()
        if not cleaned:
            continue
        bullet_id = _followup_bullet_id(weekly_review_version_id, index, cleaned)
        followups.append(
            {
                "bullet_id": bullet_id,
                "followup_bullet_id": bullet_id,
                "bullet_index": index + 1,
                "bullet_text": cleaned,
                "text": cleaned,
                "entered_by_user_id": None,
                "section_type": None,
                "created_at": created_at,
                "captured_at_utc": created_at,
                "attachments": attachments,
            }
        )
    return followups


def _build_followup_attachments(answer: Mapping[str, Any]) -> list[dict[str, Any]]:
    attachments = answer.get("attachments")
    if not isinstance(attachments, list):
        return []
    payloads: list[dict[str, Any]] = []
    for uri in attachments:
        if not isinstance(uri, str) or not uri.strip():
            continue
        payloads.append(
            {
                "attachment_id": _followup_attachment_id(uri),
                "source": "WEEKLY_REVIEW",
                "storage_uri": uri,
            }
        )
    return payloads


def _followup_bullet_id(review_id: str, index: int, text: str) -> str:
    base = f"weekly_review_followup:{review_id}:{index}:{text}"
    return f"wr_{uuid5(NAMESPACE_URL, base).hex}"


def _followup_attachment_id(uri: str) -> str:
    base = f"weekly_review_attachment:{uri.strip()}"
    return f"att_{uuid5(NAMESPACE_URL, base).hex}"


def _build_evidence_bundle(commentary_json: Mapping[str, Any], now: datetime) -> dict[str, Any]:
    attachments: list[str] = []
    for answer in commentary_json.values() if isinstance(commentary_json, Mapping) else []:
        if not isinstance(answer, Mapping):
            continue
        for uri in answer.get("attachments") or []:
            if isinstance(uri, str) and uri.strip():
                attachments.append(uri)
    attachment_links = [{"type": "gcs_uri", "uri": uri} for uri in attachments]
    return {
        "attachment_gcs_uris": attachments,
        "evidence_links": attachment_links,
        "generated_at": now.isoformat(),
    }


def _prompt_related_record_id(*, site_id: str, week_start_date: date, reviewer_id: str) -> str:
    return f"weekly_review:{site_id}:{week_start_date.isoformat()}:{reviewer_id}"


def run_weekly_review_prompt(
    *,
    tenant_id: str,
    site_id: str,
    weekly_review_flow: WeeklyReviewFlowService,
    prompt_log_store: CadencePromptLogStore | None,
    now_utc: datetime | None = None,
    prompt_window_mins: int = 15,
) -> list[CadencePromptRecord]:
    return weekly_review_flow.prompt_due_reviews(
        tenant_id=tenant_id,
        site_id=site_id,
        prompt_log_store=prompt_log_store,
        now=now_utc,
        prompt_window_mins=prompt_window_mins,
    )
