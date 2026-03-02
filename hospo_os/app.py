import dataclasses
import os
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import psycopg
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.datastructures import UploadFile as StarletteUploadFile

from hospo_os.action_hub.alerts import InMemoryAlertStore
from hospo_os.action_hub.attachments import AttachmentStore
from hospo_os.action_hub.candidates import InMemoryCandidateStore
from hospo_os.action_hub.config import get_effective_config
from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.metrics import ActionHubMetricsSources, build_action_hub_metrics_service
from hospo_os.action_hub.monitoring import log_webhook_ingest_failure
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore
from hospo_os.action_hub.task_extraction import (
    TaskDraftService,
    TaskExtractionSettings,
    task_extraction_settings_from_policy,
)
from hospo_os.action_hub.tasks import InMemoryTaskMetaStore, InMemoryTaskStore
from hospo_os.action_hub.telegram_confirmation import DraftEditSessionStore
from hospo_os.action_hub.telegram_inbound import (
    DEFAULT_TELEGRAM_BOT_TOKEN_ENV,
    TELEGRAM_SECRET_HEADER,
    TelegramWebhookAuthError,
    TelegramWebhookHandler,
    TelegramWebhookPayloadError,
    TelegramWebhookSettings,
    build_default_telegram_handler,
)
from hospo_os.action_hub.telegram_tasks import TaskUpdateSessionStore
from hospo_os.agent_runs import InMemoryAgentRunStore
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore, InviteError
from hospo_os.auth.rbac import RBACError, UserContext, assert_role_allowed, normalize_role
from hospo_os.cadence_engine.booking_pace import InMemoryBookingSnapshotStore
from hospo_os.cadence_engine.config import get_effective_cadence_config
from hospo_os.cadence_engine.forecast_ui import render_forecast_page
from hospo_os.cadence_engine.forecasting import (
    FORECAST_APPROVAL_ACTION,
    ForecastService,
    InMemoryForecastActualsStore,
    InMemoryForecastApprovalSessionStore,
    InMemoryForecastVersionStore,
)
from hospo_os.cadence_engine.metrics import (
    CadenceMetricsSources,
    InMemoryCadenceMetricsStore,
    build_cadence_metrics_service,
)
from hospo_os.cadence_engine.shift_report_flow import (
    CLAIM_CALLBACK_PREFIX,
    EDIT_CALLBACK_PREFIX,
    RERECORD_CALLBACK_PREFIX,
    SUBMIT_CALLBACK_PREFIX,
    InMemoryShiftReportSectionStore,
    InMemoryShiftReportSessionStore,
    InMemoryShiftReportStore,
    ShiftReportFlowService,
)
from hospo_os.cadence_engine.shift_report_prompter import CadencePromptLogStore
from hospo_os.cadence_engine.telegram_inbound import (
    CadenceTelegramWebhookAuthError,
    CadenceTelegramWebhookHandler,
    CadenceTelegramWebhookPayloadError,
    CadenceTelegramWebhookSettings,
    build_default_cadence_telegram_handler,
)
from hospo_os.cadence_engine.weekly_review_flow import (
    InMemoryWeeklyReviewSessionStore,
    InMemoryWeeklyReviewVersionStore,
    WeeklyReviewFlowService,
)
from hospo_os.config.loader import require_config_dir, validate_required_configs
from hospo_os.connectors.xero.oauth import (
    XeroOAuthConfigError,
    XeroOAuthError,
    XeroOAuthService,
    XeroOAuthSettings,
    XeroOAuthStateError,
    XeroOAuthTenantError,
    XeroOAuthTokenError,
    build_default_xero_oauth_service,
    fetch_xero_connections,
)
from hospo_os.connectors.toast.auth import ToastAuthService, ToastAuthSettings
from hospo_os.connectors.toast.backfill import ToastSiteConfigLoader
from hospo_os.connectors.toast.runner import (
    apply_toast_connector_ddls,
    run_toast_backfill,
    run_toast_incremental,
)
from hospo_os.connectors.xero.runner import (
    apply_xero_connector_ddls,
    build_bigquery_adapter,
    run_xero_backfill,
    run_xero_incremental,
)
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.llm.gemini import (
    DEFAULT_GEMINI_API_ENV,
    GeminiClient,
    GeminiSettings,
    InMemoryLlmClient,
)
from hospo_os.llm.openai_client import (
    DEFAULT_OPENAI_API_ENV,
    OpenAIClient,
    OpenAISettings,
)
from hospo_os.onboarding.cleanroom_gate import CleanroomGateRunner, render_gate_report_html
from hospo_os.onboarding.config import get_effective_onboarding_config
from hospo_os.onboarding.connectors import ConnectorStatus, InMemoryConnectorStatusStore
from hospo_os.onboarding.metrics import (
    OnboardingMetricsSources,
    build_onboarding_metrics_service,
)
from hospo_os.onboarding.state_machine import (
    ActivationBlockedError,
    OnboardingService,
    build_default_onboarding_service,
)
from hospo_os.onboarding.status_dashboard import (
    CONNECTOR_ORDER,
    build_connector_detail_snapshot,
    build_tenant_detail_snapshot,
    build_tenant_status_snapshot,
    render_connector_detail_page,
    render_onboarding_status_page,
    render_tenant_detail_page,
)
from hospo_os.onboarding.telegram_onboarding import (
    InMemoryGroupInviteStore,
    TelegramOnboardingService,
)
from hospo_os.onboarding.xero_mapping import (
    InMemoryClarificationStore,
    InMemoryMappingDecisionStore,
    XeroMappingService,
)
from hospo_os.org_memory.chunking import InMemoryOrgMemoryChunkStore
from hospo_os.org_memory.config import get_effective_org_memory_config
from hospo_os.org_memory.documents import InMemoryOrgMemoryDocumentStore
from hospo_os.org_memory.embeddings import (
    InMemoryEmbeddingClient,
    InMemoryOrgMemoryEmbeddingStore,
)
from hospo_os.org_memory.retrieval import (
    InMemoryOrgMemoryRetrievalLogStore,
    OrgMemoryRetrievalService,
)
from hospo_os.org_memory.telegram import OrgMemoryTelegramService
from hospo_os.storage.gcs import GoogleCloudGcsClient, InMemoryGcsClient
from hospo_os.storage.postgres import PostgresClient
from hospo_os.storage.secrets import GcpSecretManager
from hospo_os.storage.postgres_stores import (
    PostgresAgentRunStore,
    PostgresAlertStore,
    PostgresAuditLogStore,
    PostgresBookingSnapshotStore,
    PostgresCadenceMetricsStore,
    PostgresCadencePromptLogStore,
    PostgresCandidateStore,
    PostgresChatBindingStore,
    PostgresClarificationStore,
    PostgresConfigPinStore,
    PostgresConnectorStatusStore,
    PostgresDraftEditSessionStore,
    PostgresEventLogStore,
    PostgresForecastActualsStore,
    PostgresForecastApprovalSessionStore,
    PostgresForecastVersionStore,
    PostgresGroupInviteStore,
    PostgresIdempotencyStore,
    PostgresIdentityStore,
    PostgresMappingDecisionStore,
    PostgresOnboardingConfigDraftStore,
    PostgresOnboardingGateRunStore,
    PostgresOnboardingRunStore,
    PostgresOrgMemoryChunkStore,
    PostgresOrgMemoryDocumentStore,
    PostgresOrgMemoryEmbeddingStore,
    PostgresOrgMemoryRetrievalLogStore,
    PostgresShiftReportSectionStore,
    PostgresShiftReportSessionStore,
    PostgresShiftReportStore,
    PostgresSiteStore,
    PostgresSourceMessageStore,
    PostgresTaskDraftStore,
    PostgresTaskMetaStore,
    PostgresTaskStore,
    PostgresTaskUndoSessionStore,
    PostgresTaskUpdateSessionStore,
    PostgresTenantStore,
    PostgresWeeklyReviewSessionStore,
    PostgresWeeklyReviewVersionStore,
)
from hospo_os.telegram.client import InMemoryTelegramClient, TelegramApiClient
from hospo_os.telegram.files import TelegramApiFileClient, TelegramFileClient
from hospo_os.virtual_controller.category_override_ui import render_category_override_page
from hospo_os.virtual_controller.category_overrides import (
    CategoryOverrideError,
    CategoryOverrideService,
    build_default_category_override_service,
)
from hospo_os.virtual_controller.controller_pack_dashboard import render_controller_pack_page
from hospo_os.virtual_controller.controller_packs import (
    PACK_TYPES,
    ControllerPackService,
    build_default_controller_pack_service,
)
from hospo_os.virtual_controller.dashboard import (
    VirtualControllerDashboardService,
    apply_document_access,
    build_default_dashboard_service,
    coerce_alert_row,
    coerce_task_row,
    scrub_evidence_bundle,
)
from hospo_os.virtual_controller.email_ingest import (
    InboundEmailAttachment,
    InboundEmailIngestService,
    InboundEmailPayloadError,
    build_default_email_ingest_service,
    parse_inbound_email_payload,
)
from hospo_os.virtual_controller.manual_upload import (
    ManualUploadError,
    ManualUploadFile,
    ManualUploadIngestService,
    build_default_manual_upload_service,
)
from hospo_os.virtual_controller.upload_ui import render_manual_upload_page


def _require_str(payload: Mapping[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str):
        raise HTTPException(status_code=400, detail=f"Missing {field}")
    trimmed = value.strip()
    if not trimmed:
        raise HTTPException(status_code=400, detail=f"Missing {field}")
    return trimmed


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        trimmed = value.strip()
        return trimmed or None
    return str(value)


def _require_mapping(payload: Mapping[str, Any], field: str) -> Mapping[str, Any]:
    value = payload.get(field)
    if not isinstance(value, dict):
        raise HTTPException(status_code=400, detail=f"Missing {field}")
    return value


def _schema_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "docs" / "schemas"


def _validate_startup_configs() -> None:
    config_dir = require_config_dir()
    schema_dir = _schema_dir()
    validate_required_configs(
        config_dir=config_dir,
        tenant_schema_pointer=schema_dir / "tenant_config.schema.latest.json",
        site_schema_pointer=schema_dir / "site_config.schema.latest.json",
    )


_ROUTER_MESSAGE_KEYS = (
    "message",
    "edited_message",
    "channel_post",
    "edited_channel_post",
)
_CADENCE_CALLBACK_PREFIXES = (
    f"{CLAIM_CALLBACK_PREFIX}|",
    f"{RERECORD_CALLBACK_PREFIX}|",
    f"{EDIT_CALLBACK_PREFIX}|",
    f"{SUBMIT_CALLBACK_PREFIX}|",
    f"{FORECAST_APPROVAL_ACTION}:",
)

_PG_CLIENT: PostgresClient | None = None


def _env_truthy(value: str | None) -> bool:
    if not value:
        return False
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _use_postgres() -> bool:
    return bool(os.environ.get("HOSPO_DB_DSN") or os.environ.get("HOSPO_DB_HOST"))


def _get_postgres_client() -> PostgresClient:
    global _PG_CLIENT
    if _PG_CLIENT is None:
        _PG_CLIENT = PostgresClient.from_env()
    return _PG_CLIENT


def _initialize_postgres_tables(pg: PostgresClient) -> None:
    try:
        pg.execute("SELECT 1")
        PostgresChatBindingStore(pg)
        PostgresSourceMessageStore(pg)
        PostgresIdentityStore(pg)
        PostgresTaskStore(pg)
        PostgresTaskMetaStore(pg)
        PostgresTaskDraftStore(pg)
        PostgresCandidateStore(pg)
        PostgresAlertStore(pg)
        PostgresDraftEditSessionStore(pg)
        PostgresTaskUpdateSessionStore(pg)
        PostgresTaskUndoSessionStore(pg)
        PostgresShiftReportStore(pg)
        PostgresShiftReportSectionStore(pg)
        PostgresShiftReportSessionStore(pg)
        PostgresAuditLogStore(pg)
        PostgresEventLogStore(pg)
        PostgresIdempotencyStore(pg)
    except psycopg.Error as exc:
        raise RuntimeError(
            "Postgres is unreachable; cannot start with HOSPO_DB_DSN/HOSPO_DB_HOST set."
        ) from exc


def _use_real_gcs() -> bool:
    return _env_truthy(os.environ.get("HOSPO_GCS_USE_REAL"))


def _use_real_telegram() -> bool:
    return _env_truthy(os.environ.get("HOSPO_TELEGRAM_USE_REAL"))


def _require_persistent_storage() -> None:
    if _use_real_telegram() or _use_real_gcs():
        if not _use_postgres():
            raise RuntimeError(
                "Postgres is required when using real Telegram/GCS. "
                "Set HOSPO_DB_DSN or HOSPO_DB_HOST."
            )
    if _use_real_gcs() and not os.environ.get("HOSPO_GCP_PROJECT"):
        raise RuntimeError("Missing HOSPO_GCP_PROJECT for GCS-backed storage.")


def _build_openai_client() -> OpenAIClient | None:
    api_key = os.environ.get(DEFAULT_OPENAI_API_ENV, "").strip()
    if not api_key:
        return None
    return OpenAIClient(OpenAISettings.from_env())


def _build_gemini_client() -> GeminiClient | None:
    api_key = os.environ.get(DEFAULT_GEMINI_API_ENV, "").strip()
    if not api_key:
        return None
    return GeminiClient(GeminiSettings.from_env())


def _build_task_extraction_client():
    openai_client = _build_openai_client()
    if openai_client:
        return openai_client
    gemini_client = _build_gemini_client()
    if gemini_client:
        return gemini_client
    if _use_real_telegram():
        raise RuntimeError(
            f"Missing {DEFAULT_OPENAI_API_ENV} or {DEFAULT_GEMINI_API_ENV} for task extraction."
        )
    return InMemoryLlmClient([])


def _bootstrap_token() -> str | None:
    return os.environ.get("HOSPO_BOOTSTRAP_TOKEN")


def _resolve_bot_username() -> str | None:
    return os.environ.get("HOSPO_TELEGRAM_BOT_USERNAME") or os.environ.get("TELEGRAM_BOT_USERNAME")


def _extract_update_message(update: Mapping[str, Any]) -> Mapping[str, Any] | None:
    for key in _ROUTER_MESSAGE_KEYS:
        payload = update.get(key)
        if isinstance(payload, Mapping):
            return payload
    return None


def _extract_message_text(message: Mapping[str, Any]) -> str | None:
    text = message.get("text")
    if isinstance(text, str):
        return text
    caption = message.get("caption")
    if isinstance(caption, str):
        return caption
    return None


def _extract_actor_id(message: Mapping[str, Any]) -> str | None:
    actor = message.get("from") or message.get("sender_chat")
    if not isinstance(actor, Mapping):
        return None
    actor_id = actor.get("id")
    if isinstance(actor_id, (str, int)):
        return str(actor_id)
    return None


def _extract_command(text: str | None) -> str | None:
    if not text:
        return None
    trimmed = text.strip()
    if not trimmed.startswith("/"):
        return None
    command = trimmed.split(maxsplit=1)[0]
    return command.split("@", 1)[0].lower()


def _cadence_has_active_session(
    cadence_handler: CadenceTelegramWebhookHandler,
    tenant_id: str,
    actor_id: str | None,
) -> bool:
    if not actor_id:
        return False
    shift_flow = cadence_handler.shift_report_flow
    if shift_flow is not None:
        session_store = getattr(shift_flow, "_session_store", None)
        if session_store and session_store.peek(tenant_id, actor_id):
            return True
        section_store = getattr(shift_flow, "_section_store", None)
        if section_store and section_store.find_active_by_user(tenant_id, actor_id):
            return True
    weekly_flow = cadence_handler.weekly_review_flow
    if weekly_flow is not None:
        session_store = getattr(weekly_flow, "_session_store", None)
        if session_store and session_store.peek(tenant_id, actor_id):
            return True
    forecast_service = cadence_handler.forecast_service
    if forecast_service is not None:
        approval_store = getattr(forecast_service, "_approval_sessions", None)
        if approval_store and approval_store.peek(tenant_id, actor_id):
            return True
    return False


def _should_route_to_cadence(
    update: Mapping[str, Any],
    cadence_handler: CadenceTelegramWebhookHandler,
    tenant_id: str,
) -> bool:
    callback_query = update.get("callback_query")
    if isinstance(callback_query, Mapping):
        data = callback_query.get("data")
        if isinstance(data, str) and data.startswith(_CADENCE_CALLBACK_PREFIXES):
            return True
        return False

    message = _extract_update_message(update)
    if not message:
        return False
    command = _extract_command(_extract_message_text(message))
    if command in {"/weeklyreview", "/shiftreport"}:
        return True
    actor_id = _extract_actor_id(message)
    return _cadence_has_active_session(cadence_handler, tenant_id, actor_id)


def _build_shared_telegram_handlers() -> (
    tuple[TelegramWebhookHandler, CadenceTelegramWebhookHandler]
):
    settings = TelegramWebhookSettings.from_env()
    cadence_settings = CadenceTelegramWebhookSettings.from_env()
    bot_token = os.environ.get(DEFAULT_TELEGRAM_BOT_TOKEN_ENV)
    telegram_files: TelegramFileClient | None = None
    if bot_token:
        telegram_files = TelegramApiFileClient(bot_token)

    use_postgres = _use_postgres()
    pg = _get_postgres_client() if use_postgres else None

    gcs = GoogleCloudGcsClient() if _use_real_gcs() else InMemoryGcsClient()
    if _use_real_telegram() and bot_token:
        telegram_client = TelegramApiClient(bot_token)
    else:
        telegram_client = InMemoryTelegramClient()

    identity_store = PostgresIdentityStore(pg) if use_postgres else IdentityStore()
    chat_bindings = PostgresChatBindingStore(pg) if use_postgres else InMemoryChatBindingStore()
    audit_log = PostgresAuditLogStore(pg) if use_postgres else InMemoryAuditLogStore()
    event_store = PostgresEventLogStore(pg) if use_postgres else InMemoryEventLogStore()
    group_invite_store = (
        PostgresGroupInviteStore(pg) if use_postgres else InMemoryGroupInviteStore()
    )
    clarification_store = (
        PostgresClarificationStore(pg) if use_postgres else InMemoryClarificationStore()
    )
    mapping_store = (
        PostgresMappingDecisionStore(pg) if use_postgres else InMemoryMappingDecisionStore()
    )
    xero_mapping_service = XeroMappingService(
        identity_store=identity_store,
        telegram_client=telegram_client,
        clarification_store=clarification_store,
        mapping_store=mapping_store,
        audit_log=audit_log,
        event_store=event_store,
        config_provider=get_effective_onboarding_config,
        llm_client=None,
    )
    onboarding_service = TelegramOnboardingService(
        identity_store=identity_store,
        audit_log=audit_log,
        event_store=event_store,
        telegram_client=telegram_client,
        config_provider=get_effective_onboarding_config,
        group_invite_store=group_invite_store,
        bot_username=_resolve_bot_username(),
        xero_mapping_service=xero_mapping_service,
    )

    attachment_store = AttachmentStore(
        gcs=gcs,
        bucket=settings.attachments_bucket,
        acl=settings.attachments_acl,
    )
    draft_settings = TaskExtractionSettings(
        enabled=False,
        max_output_tokens=200,
        require_human_confirmation=True,
        max_json_repair_attempts=0,
        draft_expiry_days=1,
    )

    def _task_extraction_settings_provider(
        tenant_id: str, site_id: str | None
    ) -> TaskExtractionSettings:
        if not site_id:
            return draft_settings
        try:
            config = get_effective_config(tenant_id, site_id)
        except Exception:
            return draft_settings
        policy = config.get("agents", {}).get("action_hub") or {}
        llm_runtime = config.get("llm_runtime") or {}
        return task_extraction_settings_from_policy(policy, llm_runtime)

    draft_store = PostgresTaskDraftStore(pg) if use_postgres else InMemoryTaskDraftStore()
    candidate_store = PostgresCandidateStore(pg) if use_postgres else InMemoryCandidateStore()
    task_store = PostgresTaskStore(pg) if use_postgres else InMemoryTaskStore()
    task_meta_store = PostgresTaskMetaStore(pg) if use_postgres else InMemoryTaskMetaStore()
    alert_store = PostgresAlertStore(pg) if use_postgres else InMemoryAlertStore()
    edit_sessions = PostgresDraftEditSessionStore(pg) if use_postgres else DraftEditSessionStore()
    task_update_sessions = (
        PostgresTaskUpdateSessionStore(pg) if use_postgres else TaskUpdateSessionStore()
    )
    draft_service = TaskDraftService(
        llm_client=_build_task_extraction_client(),
        draft_store=draft_store,
        agent_runs=PostgresAgentRunStore(pg) if use_postgres else InMemoryAgentRunStore(),
        audit_log=audit_log,
        settings=draft_settings,
        settings_provider=_task_extraction_settings_provider,
        attachment_store=attachment_store,
    )
    org_memory_chunk_store = (
        PostgresOrgMemoryChunkStore(pg) if use_postgres else InMemoryOrgMemoryChunkStore()
    )
    org_memory_embedding_store = (
        PostgresOrgMemoryEmbeddingStore(pg) if use_postgres else InMemoryOrgMemoryEmbeddingStore()
    )
    org_memory_retrieval_log = (
        PostgresOrgMemoryRetrievalLogStore(pg)
        if use_postgres
        else InMemoryOrgMemoryRetrievalLogStore()
    )
    org_memory_retrieval = OrgMemoryRetrievalService(
        embedding_client=InMemoryEmbeddingClient(),
        embedding_store=org_memory_embedding_store,
        chunk_store=org_memory_chunk_store,
        retrieval_log_store=org_memory_retrieval_log,
    )
    org_memory_docs = (
        PostgresOrgMemoryDocumentStore(pg) if use_postgres else InMemoryOrgMemoryDocumentStore()
    )
    org_memory_service = OrgMemoryTelegramService(
        telegram_client=telegram_client,
        identity_store=identity_store,
        retrieval_service=org_memory_retrieval,
        document_store=org_memory_docs,
        gcs=gcs,
        config_provider=get_effective_org_memory_config,
        llm_client=None,
        candidate_store=candidate_store,
        task_draft_store=draft_store,
    )

    action_hub_handler = TelegramWebhookHandler(
        settings=settings,
        gcs=gcs,
        idempotency=PostgresIdempotencyStore(pg) if use_postgres else IdempotencyStore(),
        source_messages=PostgresSourceMessageStore(pg)
        if use_postgres
        else InMemorySourceMessageStore(),
        identity_store=identity_store,
        chat_bindings=chat_bindings,
        audit_log=audit_log,
        draft_service=draft_service,
        draft_store=draft_store,
        candidate_store=candidate_store,
        task_store=task_store,
        task_meta_store=task_meta_store,
        alert_store=alert_store,
        telegram_client=telegram_client,
        telegram_file_client=telegram_files,
        edit_sessions=edit_sessions,
        task_update_sessions=task_update_sessions,
        onboarding_service=onboarding_service,
        org_memory_service=org_memory_service,
    )

    forecast_versions = (
        PostgresForecastVersionStore(pg) if use_postgres else InMemoryForecastVersionStore()
    )
    forecast_actuals = (
        PostgresForecastActualsStore(pg) if use_postgres else InMemoryForecastActualsStore()
    )
    forecast_service = ForecastService(
        version_store=forecast_versions,
        actuals_store=forecast_actuals,
        booking_snapshot_store=PostgresBookingSnapshotStore(pg)
        if use_postgres
        else InMemoryBookingSnapshotStore(),
        approval_session_store=PostgresForecastApprovalSessionStore(pg)
        if use_postgres
        else InMemoryForecastApprovalSessionStore(),
        identity_store=identity_store,
        telegram_client=telegram_client,
    )
    shift_report_flow = ShiftReportFlowService(
        report_store=PostgresShiftReportStore(pg) if use_postgres else InMemoryShiftReportStore(),
        section_store=PostgresShiftReportSectionStore(pg)
        if use_postgres
        else InMemoryShiftReportSectionStore(),
        session_store=PostgresShiftReportSessionStore(pg)
        if use_postgres
        else InMemoryShiftReportSessionStore(),
        telegram_client=telegram_client,
        identity_store=identity_store,
        audit_log=audit_log,
        llm_client=_build_openai_client(),
    )
    weekly_review_flow = WeeklyReviewFlowService(
        version_store=PostgresWeeklyReviewVersionStore(pg)
        if use_postgres
        else InMemoryWeeklyReviewVersionStore(),
        session_store=PostgresWeeklyReviewSessionStore(pg)
        if use_postgres
        else InMemoryWeeklyReviewSessionStore(),
        actuals_store=forecast_actuals,
        forecast_version_store=forecast_versions,
        identity_store=identity_store,
        telegram_client=telegram_client,
    )
    cadence_handler = CadenceTelegramWebhookHandler(
        settings=cadence_settings,
        gcs=gcs,
        idempotency=PostgresIdempotencyStore(pg) if use_postgres else IdempotencyStore(),
        source_messages=PostgresSourceMessageStore(pg)
        if use_postgres
        else InMemorySourceMessageStore(),
        identity_store=identity_store,
        chat_bindings=chat_bindings,
        audit_log=audit_log,
        telegram_file_client=telegram_files,
        telegram_client=telegram_client,
        shift_report_flow=shift_report_flow,
        forecast_service=forecast_service,
        weekly_review_flow=weekly_review_flow,
        onboarding_service=onboarding_service,
    )

    return action_hub_handler, cadence_handler


def create_app(
    *,
    telegram_handler: TelegramWebhookHandler | None = None,
    cadence_telegram_handler: CadenceTelegramWebhookHandler | None = None,
    forecast_service: ForecastService | None = None,
    cadence_prompt_log_store: CadencePromptLogStore | None = None,
    onboarding_service: OnboardingService | None = None,
    gate_runner: CleanroomGateRunner | None = None,
    email_ingest_service: InboundEmailIngestService | None = None,
    manual_upload_service: ManualUploadIngestService | None = None,
    category_override_service: CategoryOverrideService | None = None,
    controller_pack_service: ControllerPackService | None = None,
    dashboard_service: VirtualControllerDashboardService | None = None,
    xero_oauth_service: XeroOAuthService | None = None,
) -> FastAPI:
    _require_persistent_storage()
    _validate_startup_configs()
    app = FastAPI(title="Hospo-OS", version="0.1.0")
    use_postgres = _use_postgres()
    pg = _get_postgres_client() if use_postgres else None
    if use_postgres and pg is not None:
        _initialize_postgres_tables(pg)
        app.state.postgres = pg

        @app.on_event("shutdown")
        def _close_postgres_pool() -> None:
            pg.close()

    if telegram_handler is None and cadence_telegram_handler is None:
        handler, cadence_handler = _build_shared_telegram_handlers()
    else:
        handler = telegram_handler or build_default_telegram_handler()
        cadence_handler = cadence_telegram_handler or build_default_cadence_telegram_handler()
    app.state.telegram_handler = handler
    app.state.cadence_telegram_handler = cadence_handler
    app.state.metrics_service = build_action_hub_metrics_service(
        sources=ActionHubMetricsSources(
            task_store=getattr(handler, "task_store", None),
            candidate_store=getattr(handler, "candidate_store", None),
            draft_store=getattr(handler, "draft_store", None),
            audit_log=getattr(handler, "audit_log", None),
        )
    )
    resolved_forecast_service = forecast_service or cadence_handler.forecast_service
    if resolved_forecast_service is None:
        if use_postgres and pg is not None:
            resolved_forecast_service = ForecastService(
                version_store=PostgresForecastVersionStore(pg),
                actuals_store=PostgresForecastActualsStore(pg),
                booking_snapshot_store=PostgresBookingSnapshotStore(pg),
                approval_session_store=PostgresForecastApprovalSessionStore(pg),
                identity_store=getattr(cadence_handler, "identity_store", IdentityStore()),
                telegram_client=getattr(cadence_handler, "telegram_client", None),
                cadence_config_provider=get_effective_cadence_config,
                effective_config_provider=get_effective_config,
            )
        else:
            resolved_forecast_service = ForecastService(
                version_store=InMemoryForecastVersionStore(),
                actuals_store=InMemoryForecastActualsStore(),
                booking_snapshot_store=InMemoryBookingSnapshotStore(),
                identity_store=getattr(cadence_handler, "identity_store", IdentityStore()),
                telegram_client=getattr(cadence_handler, "telegram_client", None),
                cadence_config_provider=get_effective_cadence_config,
                effective_config_provider=get_effective_config,
            )
    app.state.forecast_service = resolved_forecast_service
    shift_flow = cadence_handler.shift_report_flow
    weekly_review_flow = cadence_handler.weekly_review_flow
    resolved_prompt_log_store = cadence_prompt_log_store
    if resolved_prompt_log_store is None and use_postgres and pg is not None:
        resolved_prompt_log_store = PostgresCadencePromptLogStore(pg)
    app.state.cadence_metrics_service = build_cadence_metrics_service(
        sources=CadenceMetricsSources(
            report_store=getattr(shift_flow, "_report_store", None),
            section_store=getattr(shift_flow, "_section_store", None),
            prompt_log_store=resolved_prompt_log_store,
            weekly_review_store=getattr(weekly_review_flow, "_version_store", None),
            forecast_version_store=getattr(resolved_forecast_service, "_version_store", None),
            forecast_actuals_store=getattr(resolved_forecast_service, "_actuals_store", None),
            metrics_store=PostgresCadenceMetricsStore(pg)
            if use_postgres and pg is not None
            else InMemoryCadenceMetricsStore(),
            audit_log=getattr(cadence_handler, "audit_log", None),
        )
    )
    resolved_onboarding_service = onboarding_service
    resolved_gate_runner = gate_runner
    connector_status_store = None
    if resolved_onboarding_service is None:
        if use_postgres and pg is not None:
            connector_status_store = PostgresConnectorStatusStore(pg)
            resolved_gate_runner = gate_runner or CleanroomGateRunner(
                connector_status_store=connector_status_store,
                telegram_client=getattr(handler, "telegram_client", None),
            )
            resolved_onboarding_service = OnboardingService(
                run_store=PostgresOnboardingRunStore(pg),
                gate_store=PostgresOnboardingGateRunStore(pg),
                tenant_store=PostgresTenantStore(pg),
                site_store=PostgresSiteStore(pg),
                config_store=PostgresOnboardingConfigDraftStore(pg),
                config_pin_store=PostgresConfigPinStore(pg),
                audit_log=getattr(handler, "audit_log", PostgresAuditLogStore(pg)),
                event_store=getattr(handler, "event_store", PostgresEventLogStore(pg)),
                gate_runner=resolved_gate_runner,
            )
        else:
            connector_status_store = InMemoryConnectorStatusStore()
            resolved_gate_runner = gate_runner or CleanroomGateRunner(
                connector_status_store=connector_status_store,
                telegram_client=getattr(handler, "telegram_client", None),
            )
            resolved_onboarding_service = build_default_onboarding_service(
                gate_runner=resolved_gate_runner
            )
    if connector_status_store is None and resolved_gate_runner is not None:
        connector_status_store = getattr(resolved_gate_runner, "_connector_status_store", None)
    if connector_status_store is None:
        connector_status_store = InMemoryConnectorStatusStore()
    app.state.onboarding_service = resolved_onboarding_service
    app.state.onboarding_connector_status_store = connector_status_store
    resolved_xero_oauth_service = xero_oauth_service or build_default_xero_oauth_service(
        connector_status_store=connector_status_store
    )
    app.state.xero_oauth_service = resolved_xero_oauth_service
    resolved_email_ingest_service = email_ingest_service or build_default_email_ingest_service()
    app.state.email_ingest_service = resolved_email_ingest_service
    resolved_manual_upload_service = manual_upload_service or build_default_manual_upload_service()
    app.state.manual_upload_service = resolved_manual_upload_service
    resolved_category_override_service = (
        category_override_service or build_default_category_override_service()
    )
    app.state.category_override_service = resolved_category_override_service
    resolved_controller_pack_service = (
        controller_pack_service or build_default_controller_pack_service()
    )
    app.state.controller_pack_service = resolved_controller_pack_service
    resolved_dashboard_service = dashboard_service or build_default_dashboard_service()
    app.state.vc_dashboard_service = resolved_dashboard_service
    onboarding_telegram = getattr(handler, "onboarding_service", None)
    onboarding_mapping = getattr(onboarding_telegram, "_xero_mapping", None)
    clarification_store = getattr(onboarding_mapping, "_clarifications", None)
    app.state.onboarding_metrics_service = build_onboarding_metrics_service(
        sources=OnboardingMetricsSources(
            run_store=getattr(resolved_onboarding_service, "_run_store", None),
            gate_store=getattr(resolved_onboarding_service, "_gate_store", None),
            connector_status_store=connector_status_store,
            audit_log=getattr(resolved_onboarding_service, "_audit_log", None),
            event_store=getattr(resolved_onboarding_service, "_event_store", None),
            clarification_store=clarification_store,
        )
    )

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

    @app.get("/health_check")
    def health_check() -> dict:
        return {"ok": True}

    @app.get("/connectors/xero/oauth/start")
    def xero_oauth_start(tenant_id: str, site_id: str | None = None) -> RedirectResponse:
        service = app.state.xero_oauth_service
        try:
            redirect_url = service.start_auth(tenant_id=tenant_id, site_id=site_id)
        except XeroOAuthConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        except XeroOAuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return RedirectResponse(url=redirect_url, status_code=302)

    @app.get("/connectors/xero/oauth/callback", response_class=HTMLResponse)
    def xero_oauth_callback(
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
        error_description: str | None = None,
    ) -> HTMLResponse:
        if error:
            detail = error_description or error
            raise HTTPException(status_code=400, detail=detail)
        if not code or not state:
            raise HTTPException(status_code=400, detail="Missing code or state")
        service = app.state.xero_oauth_service
        try:
            result = service.handle_callback(code=code, state=state)
        except XeroOAuthStateError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except XeroOAuthTokenError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except XeroOAuthTenantError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except XeroOAuthConfigError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        body = (
            "<html><body>"
            "<h2>Xero connected</h2>"
            f"<p>Tenant: {result.tenant_id}</p>"
            f"<p>Connector account: {result.external_account_id}</p>"
            "</body></html>"
        )
        return HTMLResponse(body)

    @app.get("/callback", response_class=HTMLResponse)
    def xero_oauth_callback_alias(
        code: str | None = None,
        state: str | None = None,
        error: str | None = None,
        error_description: str | None = None,
    ) -> HTMLResponse:
        return xero_oauth_callback(
            code=code,
            state=state,
            error=error,
            error_description=error_description,
        )

    def _resolve_latest_xero_status(tenant_id: str) -> ConnectorStatus:
        status_store = app.state.onboarding_connector_status_store
        statuses = status_store.list_for_tenant(tenant_id)
        candidates = [entry for entry in statuses if entry.connector_name == "xero"]
        if not candidates:
            raise HTTPException(status_code=404, detail="No Xero connector status found")
        candidates.sort(key=lambda entry: entry.last_checked_at, reverse=True)
        return candidates[0]

    @app.post("/connectors/xero/bq/apply")
    def xero_apply_bq(tenant_id: str) -> dict:
        bq = build_bigquery_adapter()
        ddls = apply_xero_connector_ddls(tenant_id=tenant_id, bq=bq)
        return {"status": "applied", "tables": sorted(ddls.keys())}

    @app.post("/connectors/xero/backfill")
    def xero_backfill(
        tenant_id: str,
        months: int | None = None,
    ) -> dict:
        status_store = app.state.onboarding_connector_status_store
        result = run_xero_backfill(
            tenant_id=tenant_id,
            status_store=status_store,
            months=months,
        )
        return {
            "tenant_id": result.tenant_id,
            "run_id": result.run_id,
            "status": result.status,
            "window": result.window.as_dict(),
            "counts": dict(result.counts),
            "raw_gcs_uris": dict(result.raw_gcs_uris),
            "started_at": result.started_at.isoformat(),
            "finished_at": result.finished_at.isoformat(),
        }

    @app.post("/connectors/xero/incremental")
    def xero_incremental(
        tenant_id: str,
        site_id: str | None = None,
    ) -> dict:
        status_store = app.state.onboarding_connector_status_store
        result = run_xero_incremental(
            tenant_id=tenant_id,
            status_store=status_store,
            site_id=site_id,
        )
        return {
            "tenant_id": result.tenant_id,
            "run_id": result.run_id,
            "status": result.status,
            "counts": dict(result.counts),
            "raw_gcs_uris": dict(result.raw_gcs_uris),
            "cursor_updates": dict(result.cursor_updates),
            "started_at": result.started_at.isoformat(),
            "finished_at": result.finished_at.isoformat(),
        }

    @app.get("/connectors/xero/connections")
    def xero_connections(tenant_id: str) -> dict:
        status = _resolve_latest_xero_status(tenant_id)
        secret_manager = GcpSecretManager()
        secret = secret_manager.fetch(status.secret_ref)
        settings = XeroOAuthSettings.from_env()
        connections = fetch_xero_connections(settings=settings, token_payload=secret.payload)
        serialized = []
        for entry in connections:
            to_dict = getattr(entry, "to_dict", None)
            if callable(to_dict):
                serialized.append(dict(to_dict()))
            else:
                serialized.append(dict(getattr(entry, "__dict__", {"value": str(entry)})))
        return {"tenant_id": tenant_id, "connections": serialized}

    @app.post("/connectors/toast/connect")
    def toast_connect(
        tenant_id: str,
        site_id: str,
        restaurant_guid: str | None = None,
        restaurant_external_id: str | None = None,
    ) -> dict:
        if not restaurant_guid or not restaurant_external_id:
            loader = ToastSiteConfigLoader()
            site_cfg = loader.load(tenant_id, site_id)
            restaurant_guid = restaurant_guid or site_cfg.restaurant_guid
            restaurant_external_id = restaurant_external_id or site_cfg.restaurant_external_id
        settings = ToastAuthSettings.from_env()
        service = ToastAuthService(
            settings=settings,
            status_store=app.state.onboarding_connector_status_store,
        )
        status = service.connect(
            tenant_id=tenant_id,
            site_id=site_id,
            restaurant_guid=restaurant_guid,
            restaurant_external_id=restaurant_external_id,
        )
        return status.as_dict()

    @app.post("/connectors/toast/bq/apply")
    def toast_apply_bq(tenant_id: str) -> dict:
        bq = build_bigquery_adapter()
        ddls = apply_toast_connector_ddls(tenant_id=tenant_id, bq=bq)
        return {"status": "applied", "tables": sorted(ddls.keys())}

    @app.post("/connectors/toast/backfill")
    def toast_backfill(
        tenant_id: str,
        site_id: str,
        days: int | None = None,
    ) -> dict:
        status_store = app.state.onboarding_connector_status_store
        result = run_toast_backfill(
            tenant_id=tenant_id,
            site_id=site_id,
            status_store=status_store,
            days=days,
        )
        return {
            "tenant_id": result.tenant_id,
            "run_id": result.run_id,
            "status": result.status,
            "window": result.window.as_dict(),
            "counts": dict(result.counts),
            "raw_gcs_uris": dict(result.raw_gcs_uris),
            "started_at": result.started_at.isoformat(),
            "finished_at": result.finished_at.isoformat(),
        }

    @app.post("/connectors/toast/incremental")
    def toast_incremental(
        tenant_id: str,
        site_id: str,
    ) -> dict:
        status_store = app.state.onboarding_connector_status_store
        result = run_toast_incremental(
            tenant_id=tenant_id,
            site_id=site_id,
            status_store=status_store,
        )
        return {
            "tenant_id": result.tenant_id,
            "run_id": result.run_id,
            "status": result.status,
            "window": result.window.as_dict(),
            "counts": dict(result.counts),
            "cursor_updates": dict(result.cursor_updates),
            "started_at": result.started_at.isoformat(),
            "finished_at": result.finished_at.isoformat(),
        }

    @app.post("/integrations/telegram/webhook")
    async def telegram_webhook(
        request: Request,
        tenant_id: str,
        site_id: str | None = None,
    ) -> dict:
        secret = request.headers.get(TELEGRAM_SECRET_HEADER)
        payload = await request.json()
        use_cadence = _should_route_to_cadence(payload, cadence_handler, tenant_id)
        if use_cadence:
            try:
                return cadence_handler.handle_update(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    update=payload,
                    secret_token=secret,
                )
            except CadenceTelegramWebhookAuthError as exc:
                if getattr(cadence_handler, "audit_log", None):
                    log_webhook_ingest_failure(
                        audit_log=cadence_handler._audit_log,
                        tenant_id=tenant_id,
                        site_id=site_id,
                        error_type="auth_error",
                        message=str(exc),
                        payload={"reason": "invalid_secret"},
                    )
                raise HTTPException(status_code=401, detail=str(exc)) from exc
            except CadenceTelegramWebhookPayloadError as exc:
                if getattr(cadence_handler, "audit_log", None):
                    log_webhook_ingest_failure(
                        audit_log=cadence_handler._audit_log,
                        tenant_id=tenant_id,
                        site_id=site_id,
                        error_type="payload_error",
                        message=str(exc),
                        payload={"reason": "invalid_payload"},
                    )
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Exception as exc:
                if getattr(cadence_handler, "audit_log", None):
                    log_webhook_ingest_failure(
                        audit_log=cadence_handler._audit_log,
                        tenant_id=tenant_id,
                        site_id=site_id,
                        error_type="handler_error",
                        message=str(exc),
                        payload={"reason": "unhandled_exception"},
                    )
                raise

        try:
            return handler.handle_update(
                tenant_id=tenant_id,
                site_id=site_id,
                update=payload,
                secret_token=secret,
            )
        except TelegramWebhookAuthError as exc:
            if getattr(handler, "audit_log", None):
                log_webhook_ingest_failure(
                    audit_log=handler._audit_log,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    error_type="auth_error",
                    message=str(exc),
                    payload={"reason": "invalid_secret"},
                )
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except TelegramWebhookPayloadError as exc:
            if getattr(handler, "audit_log", None):
                log_webhook_ingest_failure(
                    audit_log=handler._audit_log,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    error_type="payload_error",
                    message=str(exc),
                    payload={"reason": "invalid_payload"},
                )
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            if getattr(handler, "audit_log", None):
                log_webhook_ingest_failure(
                    audit_log=handler._audit_log,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    error_type="handler_error",
                    message=str(exc),
                    payload={"reason": "unhandled_exception"},
                )
            raise

    @app.post("/integrations/telegram/cadence/webhook")
    async def cadence_telegram_webhook(
        request: Request,
        tenant_id: str,
        site_id: str | None = None,
    ) -> dict:
        secret = request.headers.get(TELEGRAM_SECRET_HEADER)
        payload = await request.json()
        try:
            return cadence_handler.handle_update(
                tenant_id=tenant_id,
                site_id=site_id,
                update=payload,
                secret_token=secret,
            )
        except CadenceTelegramWebhookAuthError as exc:
            if getattr(cadence_handler, "audit_log", None):
                log_webhook_ingest_failure(
                    audit_log=cadence_handler._audit_log,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    error_type="auth_error",
                    message=str(exc),
                    payload={"reason": "invalid_secret"},
                )
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except CadenceTelegramWebhookPayloadError as exc:
            if getattr(cadence_handler, "audit_log", None):
                log_webhook_ingest_failure(
                    audit_log=cadence_handler._audit_log,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    error_type="payload_error",
                    message=str(exc),
                    payload={"reason": "invalid_payload"},
                )
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            if getattr(cadence_handler, "audit_log", None):
                log_webhook_ingest_failure(
                    audit_log=cadence_handler._audit_log,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    error_type="handler_error",
                    message=str(exc),
                    payload={"reason": "unhandled_exception"},
                )
            raise

    @app.post("/integrations/email/webhook")
    async def inbound_email_webhook(
        request: Request,
        tenant_id: str,
        site_id: str | None = None,
    ) -> dict:
        raw_payload = await request.body()
        content_type = request.headers.get("content-type", "")
        try:
            if "multipart/form-data" in content_type:
                form = await request.form()
                fields: dict[str, Any] = {}
                attachments: list[InboundEmailAttachment] = []
                for key, value in form.multi_items():
                    if isinstance(value, StarletteUploadFile):
                        data = await value.read()
                        attachments.append(
                            InboundEmailAttachment(
                                attachment_id=key,
                                file_name=value.filename,
                                content_type=value.content_type or "application/octet-stream",
                                data=data,
                            )
                        )
                    else:
                        fields[key] = value
                payload = parse_inbound_email_payload(
                    fields,
                    raw_payload=raw_payload,
                    raw_content_type=content_type,
                    attachments=attachments,
                )
            else:
                json_payload = await request.json()
                if not isinstance(json_payload, dict):
                    raise InboundEmailPayloadError("Payload must be a JSON object")
                payload = parse_inbound_email_payload(
                    json_payload,
                    raw_payload=raw_payload,
                    raw_content_type=content_type,
                )
            result = resolved_email_ingest_service.ingest(
                tenant_id=tenant_id,
                site_id=site_id,
                payload=payload,
            )
            return result.as_dict()
        except InboundEmailPayloadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Action Hub API v1 ---

    def _require_action_hub_user(actor_id: str | None, tenant_id: str) -> UserContext:
        """Require authenticated user with any Action Hub role."""
        if not actor_id:
            raise HTTPException(status_code=401, detail="Missing actor_id")
        identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
        if identity_store is None:
            raise HTTPException(status_code=503, detail="Identity store unavailable")
        binding = identity_store.lookup_binding(tenant_id, actor_id)
        if not binding:
            raise HTTPException(status_code=403, detail="User not bound to tenant")
        return UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )

    @app.get("/api/v1/action-hub/todo")
    def action_hub_list_todo(
        tenant_id: str,
        site_id: str | None = None,
        actor_id: str | None = None,
    ) -> dict:
        """List open tasks for the user (Action Hub /todo equivalent)."""
        user = _require_action_hub_user(actor_id, tenant_id)
        handler = app.state.telegram_handler
        task_store = getattr(handler, "task_store", None)
        if task_store is None:
            raise HTTPException(status_code=503, detail="Task store unavailable")

        # Filter tasks by user's sites and roles
        site_ids = set(user.site_ids) if user.site_ids else set()
        if site_id and site_ids and site_id not in site_ids:
            raise HTTPException(status_code=403, detail="Site not accessible")

        resolved_site = site_id or (list(site_ids)[0] if site_ids else None)
        if not resolved_site:
            raise HTTPException(status_code=400, detail="No site specified or assigned")

        # Get tasks for user's roles and sites
        tasks = []
        for task in task_store.list_all():
            if task.tenant_id != tenant_id:
                continue
            if task.status not in {"open", "in_progress", "blocked"}:
                continue
            if task.site_id and site_ids and task.site_id not in site_ids:
                continue
            # Include tasks assigned to user or user's roles
            if task.assigned_to_provider_user_id == user.user_id:
                tasks.append(task)
            elif task.assigned_role and any(
                r for r in user.roles if r.lower().replace(" ", "_") == task.assigned_role.lower()
            ):
                tasks.append(task)

        return {
            "items": [
                {
                    "tenant_id": t.tenant_id,
                    "task_id": t.task_id,
                    "site_id": t.site_id,
                    "title": t.title,
                    "summary": t.summary,
                    "severity": t.severity,
                    "status": t.status,
                    "assigned_role": t.assigned_role,
                    "assigned_to_provider_user_id": t.assigned_to_provider_user_id,
                    "created_at": t.created_at.isoformat() if t.created_at else None,
                    "due_date": t.due_date,
                    "due_time_local": t.due_time_local,
                    "source_type": t.source_type,
                    "source_record_id": t.source_record_id,
                    "source_draft_id": t.source_draft_id,
                    "metadata": t.metadata,
                }
                for t in sorted(tasks, key=lambda x: x.created_at, reverse=True)
            ],
            "as_of": datetime.now(timezone.utc).isoformat(),
        }

    @app.get("/api/v1/action-hub/inbox")
    def action_hub_list_inbox(
        tenant_id: str,
        site_id: str | None = None,
        tab: str = "review",
        actor_id: str | None = None,
    ) -> dict:
        """List inbox items (drafts, triage candidates, alerts)."""
        user = _require_action_hub_user(actor_id, tenant_id)
        handler = app.state.telegram_handler
        draft_store = getattr(handler, "draft_store", None)
        candidate_store = getattr(handler, "candidate_store", None)
        alert_store = getattr(handler, "alert_store", None)

        site_ids = set(user.site_ids) if user.site_ids else set()
        if site_id and site_ids and site_id not in site_ids:
            raise HTTPException(status_code=403, detail="Site not accessible")
        resolved_site = site_id or (list(site_ids)[0] if site_ids else None)

        items = []

        # Add drafts (pending_confirm)
        if draft_store and tab in ("review", "all"):
            for draft in draft_store.list_all():
                if draft.tenant_id != tenant_id:
                    continue
                if draft.status != "pending_confirm":
                    continue
                if draft.site_id and site_ids and draft.site_id not in site_ids:
                    continue
                payload = draft.draft_task_json
                items.append({
                    "kind": "draft",
                    "item_id": draft.draft_id,
                    "label": f"Task draft: {payload.get('title', 'Untitled')}",
                    "created_at": draft.created_at.isoformat() if draft.created_at else None,
                    "site_id": draft.site_id,
                    "status": draft.status,
                    "summary": payload.get("summary", ""),
                    "linked_task_id": None,
                    "confidence_score": payload.get("confidence"),
                    "reason_codes": payload.get("reason_codes", []),
                })

        # Add triage candidates (pending)
        if candidate_store and tab in ("review", "all"):
            for candidate in candidate_store.list_all():
                if candidate.tenant_id != tenant_id:
                    continue
                if candidate.status not in ("pending", "pending_triage"):
                    continue
                if candidate.site_id and site_ids and candidate.site_id not in site_ids:
                    continue
                payload = candidate.candidate_task_json
                items.append({
                    "kind": "triage",
                    "item_id": candidate.candidate_id,
                    "label": f"Candidate: {payload.get('title', 'Untitled')}",
                    "created_at": candidate.created_at.isoformat() if candidate.created_at else None,
                    "site_id": candidate.site_id,
                    "status": candidate.status,
                    "summary": payload.get("summary", ""),
                    "linked_task_id": candidate.resolved_task_id,
                    "confidence_score": payload.get("confidence"),
                    "reason_codes": payload.get("reason_codes", []),
                })

        # Add alerts
        if alert_store and tab in ("alerts", "all"):
            for alert in alert_store.list_all():
                if alert.tenant_id != tenant_id:
                    continue
                if alert.site_id and site_ids and alert.site_id not in site_ids:
                    continue
                items.append({
                    "kind": "alert",
                    "item_id": alert.alert_id,
                    "label": f"Alert: {alert.title}",
                    "created_at": alert.created_at.isoformat() if alert.created_at else None,
                    "site_id": alert.site_id,
                    "status": alert.status,
                    "summary": "\n".join(alert.preview_lines) if alert.preview_lines else "",
                    "linked_task_id": alert.linked_task_id,
                    "severity": alert.severity,
                })

        return {
            "items": sorted(items, key=lambda x: x["created_at"], reverse=True),
            "as_of": datetime.now(timezone.utc).isoformat(),
        }

    @app.post("/api/v1/action-hub/tasks/{task_id}/complete")
    def action_hub_complete_task(
        task_id: str,
        tenant_id: str,
        site_id: str | None = None,
        actor_id: str | None = None,
    ) -> dict:
        """Mark a task as completed."""
        user = _require_action_hub_user(actor_id, tenant_id)
        handler = app.state.telegram_handler
        task_store = getattr(handler, "task_store", None)
        audit_log = getattr(handler, "audit_log", None)
        if task_store is None:
            raise HTTPException(status_code=503, detail="Task store unavailable")

        task = task_store.get(tenant_id, task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

        # Use the telegram_tasks service to handle status update
        telegram_service = getattr(handler, "_tasks", None)
        if telegram_service is None:
            # Fallback to direct update
            updated = dataclasses.replace(task, status="completed")
            task_store.update(updated)
        else:
            telegram_service._update_task_status(task, actor_id or user.user_id, "completed")
            task = task_store.get(tenant_id, task_id)

        if audit_log:
            audit_log.log(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id or "api",
                action="task_complete",
                status="success",
                message=None,
                payload={"task_id": task_id, "new_status": "completed"},
            )

        return {"status": "completed", "task_id": task_id}

    @app.post("/api/v1/action-hub/tasks/{task_id}/snooze")
    def action_hub_snooze_task(
        task_id: str,
        tenant_id: str,
        site_id: str | None = None,
        actor_id: str | None = None,
        snoozed_until: str | None = None,
    ) -> dict:
        """Snooze a task (extend due date)."""
        user = _require_action_hub_user(actor_id, tenant_id)
        handler = app.state.telegram_handler
        task_store = getattr(handler, "task_store", None)
        audit_log = getattr(handler, "audit_log", None)
        if task_store is None:
            raise HTTPException(status_code=503, detail="Task store unavailable")

        task = task_store.get(tenant_id, task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

        # Parse snooze date
        if snoozed_until:
            try:
                from datetime import datetime
                snooze_dt = datetime.fromisoformat(snoozed_until.replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid snoozed_until date format")
        else:
            # Default: snooze until tomorrow 9am
            from datetime import timedelta
            snooze_dt = datetime.now(timezone.utc) + timedelta(days=1)
            snooze_dt = snooze_dt.replace(hour=9, minute=0, second=0, microsecond=0)

        # Update task metadata with snooze info
        metadata = dict(task.metadata)
        metadata["snoozed_until"] = snooze_dt.isoformat()
        metadata["snoozed_by"] = actor_id or user.user_id

        updated = dataclasses.replace(task, due_date=snooze_dt.date().isoformat(), metadata=metadata)
        task_store.update(updated)

        if audit_log:
            audit_log.log(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id or "api",
                action="task_snooze",
                status="success",
                message=None,
                payload={"task_id": task_id, "snoozed_until": snooze_dt.isoformat()},
            )

        return {"status": "snoozed", "task_id": task_id, "snoozed_until": snooze_dt.isoformat()}

    @app.post("/api/v1/action-hub/tasks/{task_id}/reassign")
    def action_hub_reassign_task(
        task_id: str,
        tenant_id: str,
        site_id: str | None = None,
        actor_id: str | None = None,
        assigned_role: str | None = None,
        assigned_to_provider_user_id: str | None = None,
        reason: str | None = None,
    ) -> dict:
        """Reassign a task to a different role or user."""
        user = _require_action_hub_user(actor_id, tenant_id)
        handler = app.state.telegram_handler
        task_store = getattr(handler, "task_store", None)
        audit_log = getattr(handler, "audit_log", None)
        if task_store is None:
            raise HTTPException(status_code=503, detail="Task store unavailable")

        task = task_store.get(tenant_id, task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")

        # Update task with new assignment
        metadata = dict(task.metadata)
        if "reassign_requests" not in metadata:
            metadata["reassign_requests"] = []
        metadata["reassign_requests"].append({
            "actor_id": actor_id or user.user_id,
            "reason": reason,
            "assigned_role": assigned_role,
            "assigned_to_provider_user_id": assigned_to_provider_user_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
        })

        updated = dataclasses.replace(
            task,
            assigned_role=assigned_role or task.assigned_role,
            assigned_to_provider_user_id=assigned_to_provider_user_id or task.assigned_to_provider_user_id,
            metadata=metadata,
        )
        task_store.update(updated)

        if audit_log:
            audit_log.log(
                tenant_id=tenant_id,
                site_id=task.site_id,
                actor_id=actor_id or "api",
                action="task_reassign",
                status="success",
                message=None,
                payload={
                    "task_id": task_id,
                    "assigned_role": assigned_role,
                    "assigned_to_provider_user_id": assigned_to_provider_user_id,
                    "reason": reason,
                },
            )

        return {"status": "reassigned", "task_id": task_id}

    # --- Shift Report API v1 ---

    def _require_shift_report_user(actor_id: str | None, tenant_id: str) -> UserContext:
        """Require authenticated user with shift report access."""
        if not actor_id:
            raise HTTPException(status_code=401, detail="Missing actor_id")
        identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
        if identity_store is None:
            raise HTTPException(status_code=503, detail="Identity store unavailable")
        binding = identity_store.lookup_binding(tenant_id, actor_id)
        if not binding:
            raise HTTPException(status_code=403, detail="User not bound to tenant")
        return UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )

    @app.get("/api/v1/shift-reports")
    def shift_report_list(
        tenant_id: str,
        site_id: str | None = None,
        actor_id: str | None = None,
        status: str | None = None,
    ) -> dict:
        """List shift reports for the tenant/site."""
        user = _require_shift_report_user(actor_id, tenant_id)
        cadence_handler = app.state.cadence_telegram_handler
        shift_flow = getattr(cadence_handler, "shift_report_flow", None)
        if shift_flow is None:
            raise HTTPException(status_code=503, detail="Shift report service unavailable")

        report_store = getattr(shift_flow, "_report_store", None)
        if report_store is None:
            raise HTTPException(status_code=503, detail="Report store unavailable")

        site_ids = set(user.site_ids) if user.site_ids else set()
        if site_id and site_ids and site_id not in site_ids:
            raise HTTPException(status_code=403, detail="Site not accessible")

        reports = []
        for report in report_store.list_all():
            if report.tenant_id != tenant_id:
                continue
            if site_id and report.site_id != site_id:
                continue
            if status and report.status != status:
                continue
            reports.append({
                "tenant_id": report.tenant_id,
                "shift_report_id": report.shift_report_id,
                "site_id": report.site_id,
                "service_date": report.service_date.isoformat() if report.service_date else None,
                "service_name": report.service_name,
                "template_mode": report.template_mode,
                "status": report.status,
                "created_at": report.created_at.isoformat() if report.created_at else None,
                "submitted_at": report.submitted_at.isoformat() if report.submitted_at else None,
            })

        return {
            "items": sorted(reports, key=lambda x: x["created_at"], reverse=True),
            "as_of": datetime.now(timezone.utc).isoformat(),
        }

    @app.get("/api/v1/shift-reports/{shift_report_id}")
    def shift_report_detail(
        shift_report_id: str,
        tenant_id: str,
        site_id: str | None = None,
        actor_id: str | None = None,
    ) -> dict:
        """Get detailed shift report with sections."""
        user = _require_shift_report_user(actor_id, tenant_id)
        cadence_handler = app.state.cadence_telegram_handler
        shift_flow = getattr(cadence_handler, "shift_report_flow", None)
        if shift_flow is None:
            raise HTTPException(status_code=503, detail="Shift report service unavailable")

        report_store = getattr(shift_flow, "_report_store", None)
        section_store = getattr(shift_flow, "_section_store", None)
        if report_store is None or section_store is None:
            raise HTTPException(status_code=503, detail="Store unavailable")

        report = report_store.get(tenant_id, shift_report_id)
        if not report:
            raise HTTPException(status_code=404, detail="Shift report not found")

        sections = section_store.list_by_shift_report(tenant_id, shift_report_id)

        return {
            "report": {
                "tenant_id": report.tenant_id,
                "shift_report_id": report.shift_report_id,
                "site_id": report.site_id,
                "service_date": report.service_date.isoformat() if report.service_date else None,
                "service_name": report.service_name,
                "template_mode": report.template_mode,
                "status": report.status,
                "created_at": report.created_at.isoformat() if report.created_at else None,
                "created_by_user_id": report.created_by_user_id,
                "submitted_at": report.submitted_at.isoformat() if report.submitted_at else None,
                "module_answers_json": report.module_answers_json,
                "followups_text": report.followups_text,
                "evidence_bundle_json": report.evidence_bundle_json,
            },
            "sections": [
                {
                    "section_id": s.section_id,
                    "section_type": s.section_type,
                    "status": s.status,
                    "claimed_by_user_id": s.claimed_by_user_id,
                    "claimed_at": s.claimed_at.isoformat() if s.claimed_at else None,
                    "started_at": s.started_at.isoformat() if s.started_at else None,
                    "submitted_at": s.submitted_at.isoformat() if s.submitted_at else None,
                    "module_answers_json": s.module_answers_json,
                    "followups_text": s.followups_text,
                    "audio_refs_json": s.audio_refs_json,
                }
                for s in sections
            ],
            "as_of": datetime.now(timezone.utc).isoformat(),
        }

    def _require_vc_upload_access(actor_id: str | None, tenant_id: str) -> UserContext:
        if not actor_id:
            raise HTTPException(status_code=401, detail="Missing actor_id")
        identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
        if identity_store is None:
            raise HTTPException(status_code=503, detail="Identity store unavailable")
        binding = identity_store.lookup_binding(tenant_id, actor_id)
        if not binding:
            raise HTTPException(status_code=403, detail="Forbidden")
        user = UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )
        try:
            assert_role_allowed("invoice_bulk_upload", user)
        except RBACError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return user

    def _require_vc_category_override_access(actor_id: str | None, tenant_id: str) -> UserContext:
        if not actor_id:
            raise HTTPException(status_code=401, detail="Missing actor_id")
        identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
        if identity_store is None:
            raise HTTPException(status_code=503, detail="Identity store unavailable")
        binding = identity_store.lookup_binding(tenant_id, actor_id)
        if not binding:
            raise HTTPException(status_code=403, detail="Forbidden")
        user = UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )
        try:
            assert_role_allowed("invoice_category_override", user)
        except RBACError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        return user

    def _require_vc_dashboard_user(actor_id: str | None, tenant_id: str) -> UserContext:
        if not actor_id:
            raise HTTPException(status_code=401, detail="Missing actor_id")
        identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
        if identity_store is None:
            raise HTTPException(status_code=503, detail="Identity store unavailable")
        binding = identity_store.lookup_binding(tenant_id, actor_id)
        if not binding or not binding.active:
            raise HTTPException(status_code=403, detail="Forbidden")
        return UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )

    def _role_set(user: UserContext) -> set[str]:
        return {normalize_role(role) for role in user.roles}

    def _require_dashboard_action(action: str, user: UserContext) -> None:
        try:
            assert_role_allowed(action, user)
        except RBACError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    def _require_bootstrap_auth(request: Request) -> None:
        expected = _bootstrap_token()
        if not expected:
            raise HTTPException(status_code=503, detail="Bootstrap token not configured")
        provided = request.headers.get("x-bootstrap-token") or request.query_params.get(
            "bootstrap_token"
        )
        if not provided or provided != expected:
            raise HTTPException(status_code=401, detail="Unauthorized")

    def _resolve_site_filter(
        user: UserContext,
        site_id: str | None,
    ) -> tuple[str, ...] | None:
        roles = _role_set(user)
        is_tenant = bool(roles & {"owner", "finance", "ops_director"})
        if is_tenant:
            return (site_id,) if site_id else None
        if "gm" in roles:
            allowed_sites = tuple(site for site in user.site_ids if site)
            if site_id:
                if site_id not in allowed_sites:
                    raise HTTPException(status_code=403, detail="Forbidden")
                return (site_id,)
            return allowed_sites
        raise HTTPException(status_code=403, detail="Forbidden")

    def _resolve_config_site_id(user: UserContext, site_id: str | None) -> str | None:
        if site_id:
            return site_id
        for candidate in user.site_ids:
            if candidate:
                return candidate
        return None

    def _allow_financial_pdfs(user: UserContext, config: Mapping[str, Any]) -> bool:
        roles = _role_set(user)
        if roles & {"owner", "finance"}:
            return True
        if "gm" in roles and bool(config.get("allow_gm_view_financial_pdfs", False)):
            return True
        return False

    def _parse_filter_list(value: str | None) -> list[str] | None:
        if not value:
            return None
        items = [part.strip() for part in value.split(",")]
        cleaned = [item for item in items if item]
        return cleaned or None

    def _require_task_site_access(user: UserContext, task_site_id: str | None) -> None:
        roles = _role_set(user)
        if roles & {"owner", "finance", "ops_director"}:
            return
        if "gm" in roles and task_site_id and task_site_id in user.site_ids:
            return
        raise HTTPException(status_code=403, detail="Forbidden")

    def _require_task_role(user: UserContext, assigned_role: str | None) -> None:
        if not assigned_role:
            return
        roles = _role_set(user)
        if roles & {"owner", "finance", "ops_director"}:
            return
        if normalize_role(assigned_role) not in roles:
            raise HTTPException(status_code=403, detail="Forbidden")

    def _require_task_approval_access(user: UserContext, approver_roles: list[str] | None) -> None:
        roles = _role_set(user)
        if approver_roles:
            allowed = {normalize_role(role) for role in approver_roles}
            if roles & allowed:
                return
            raise HTTPException(status_code=403, detail="Forbidden")
        if roles & {"owner", "finance", "ops_director"}:
            return
        raise HTTPException(status_code=403, detail="Forbidden")

    def _sanitize_task_payload(
        task: Mapping[str, Any],
        *,
        allow_financial: bool,
        signed_url_provider: Callable[[str], str] | None,
    ) -> dict[str, Any]:
        payload = coerce_task_row(task)
        payload["evidence_bundle"] = scrub_evidence_bundle(
            payload.get("evidence_bundle"),
            allow_financial=allow_financial,
            signed_url_provider=signed_url_provider,
        )
        return payload

    def _sanitize_alert_payload(
        alert: Mapping[str, Any],
        *,
        allow_financial: bool,
        signed_url_provider: Callable[[str], str] | None,
    ) -> dict[str, Any]:
        payload = coerce_alert_row(alert)
        payload["evidence_bundle"] = scrub_evidence_bundle(
            payload.get("evidence_bundle"),
            allow_financial=allow_financial,
            signed_url_provider=signed_url_provider,
        )
        return payload

    def _is_pdf(content_type: str | None, file_name: str | None) -> bool:
        if content_type and content_type.lower() == "application/pdf":
            return True
        if file_name and file_name.lower().endswith(".pdf"):
            return True
        return False

    @app.get("/virtual-controller/upload", response_class=HTMLResponse)
    def manual_upload_page() -> HTMLResponse:
        return HTMLResponse(render_manual_upload_page())

    @app.post("/virtual-controller/upload")
    async def manual_upload_endpoint(request: Request) -> dict:
        content_type = request.headers.get("content-type", "")
        if "multipart/form-data" not in content_type:
            raise HTTPException(status_code=400, detail="Expected multipart/form-data")
        form = await request.form()
        files: list[UploadFile] = []
        fields: dict[str, Any] = {}
        for key, value in form.multi_items():
            if isinstance(value, StarletteUploadFile):
                files.append(value)
            else:
                fields[key] = value
        tenant_id = _require_str(fields, "tenant_id")
        actor_id = _require_str(fields, "actor_id")
        site_id = _optional_str(fields.get("site_id"))
        correlation_id = _optional_str(fields.get("correlation_id"))
        upload_id = _optional_str(fields.get("upload_id"))
        user = _require_vc_upload_access(actor_id, tenant_id)
        if not files:
            raise HTTPException(status_code=400, detail="No files provided")
        prepared_files: list[ManualUploadFile] = []
        for upload in files:
            file_name = upload.filename or None
            if not _is_pdf(upload.content_type, file_name):
                await upload.close()
                raise HTTPException(status_code=400, detail="Only PDF files are supported")
            data = await upload.read()
            await upload.close()
            if not data:
                raise HTTPException(status_code=400, detail="Empty file provided")
            prepared_files.append(
                ManualUploadFile(
                    file_name=file_name,
                    content_type=upload.content_type or "application/pdf",
                    data=data,
                )
            )
        service = app.state.manual_upload_service
        try:
            result = service.ingest(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=actor_id,
                actor_roles=user.roles,
                files=prepared_files,
                upload_id=upload_id,
                correlation_id=correlation_id,
            )
        except ManualUploadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result.as_dict()

    @app.get("/virtual-controller/category-override", response_class=HTMLResponse)
    def category_override_page() -> HTMLResponse:
        return HTMLResponse(render_category_override_page())

    @app.post("/virtual-controller/category-override")
    async def category_override_endpoint(request: Request) -> dict:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Payload must be a JSON object")
        tenant_id = _require_str(payload, "tenant_id")
        actor_id = _require_str(payload, "actor_id")
        invoice_id = _require_str(payload, "invoice_id")
        line_id = _require_str(payload, "line_id")
        supplier_key = _require_str(payload, "supplier_key")
        line_description = _require_str(payload, "line_description")
        category_id = _require_str(payload, "category_id")
        override_reason = _optional_str(payload.get("override_reason"))
        user = _require_vc_category_override_access(actor_id, tenant_id)
        service = app.state.category_override_service
        try:
            result = service.apply_override(
                tenant_id=tenant_id,
                invoice_id=invoice_id,
                line_id=line_id,
                category_id=category_id,
                actor_id=actor_id,
                actor_roles=user.roles,
                supplier_key=supplier_key,
                line_description=line_description,
                override_reason=override_reason,
            )
        except CategoryOverrideError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result.as_dict()

    @app.get("/virtual-controller/packs", response_class=HTMLResponse)
    def controller_pack_dashboard(
        tenant_id: str,
        site_id: str | None = None,
        pack_type: str | None = None,
        pack_date: str | None = None,
    ) -> HTMLResponse:
        service = app.state.controller_pack_service
        selected_pack = None
        if pack_type:
            if pack_type not in PACK_TYPES:
                raise HTTPException(status_code=400, detail="Unsupported pack_type")
            if pack_date:
                try:
                    parsed_date = date.fromisoformat(pack_date)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail="Invalid pack_date") from exc
                selected_pack = service.get_pack(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    pack_type=pack_type,
                    pack_date=parsed_date,
                )
        packs = service.list_latest_packs(tenant_id=tenant_id, site_id=site_id, limit=6)
        html = render_controller_pack_page(
            tenant_id=tenant_id,
            site_id=site_id,
            packs=packs,
            selected=selected_pack,
        )
        return HTMLResponse(html)

    @app.get("/dashboard/virtual-controller/packs", response_class=HTMLResponse)
    def controller_pack_dashboard_alias(
        tenant_id: str,
        site_id: str | None = None,
        pack_type: str | None = None,
        pack_date: str | None = None,
    ) -> HTMLResponse:
        return controller_pack_dashboard(
            tenant_id=tenant_id,
            site_id=site_id,
            pack_type=pack_type,
            pack_date=pack_date,
        )

    @app.get("/virtual-controller/packs.json")
    def controller_pack_payloads(
        tenant_id: str,
        site_id: str | None = None,
        pack_type: str | None = None,
        pack_date: str | None = None,
    ) -> dict:
        service = app.state.controller_pack_service
        if pack_type:
            if pack_type not in PACK_TYPES:
                raise HTTPException(status_code=400, detail="Unsupported pack_type")
            if not pack_date:
                raise HTTPException(status_code=400, detail="pack_date is required")
            try:
                parsed_date = date.fromisoformat(pack_date)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid pack_date") from exc
            pack = service.get_pack(
                tenant_id=tenant_id,
                site_id=site_id,
                pack_type=pack_type,
                pack_date=parsed_date,
            )
            if pack is None:
                raise HTTPException(status_code=404, detail="Pack not found")
            return {"pack": pack.as_dict()}
        packs = service.list_latest_packs(tenant_id=tenant_id, site_id=site_id, limit=6)
        return {"packs": [pack.as_dict() for pack in packs]}

    @app.get("/dashboard/virtual-controller/invoices")
    def vc_dashboard_invoices(
        tenant_id: str,
        actor_id: str,
        site_id: str | None = None,
        limit: int | None = None,
    ) -> dict:
        user = _require_vc_dashboard_user(actor_id, tenant_id)
        _require_dashboard_action("vc_dashboard_invoices_view", user)
        service = app.state.vc_dashboard_service
        config_site_id = _resolve_config_site_id(user, site_id)
        config = service.resolve_effective_config(tenant_id, config_site_id)
        allow_pdfs = _allow_financial_pdfs(user, config)
        ttl_seconds = service.signed_url_ttl_seconds(config)

        def _signed_url(uri: str) -> str:
            return service.signed_url(uri, ttl_seconds)

        invoices = [
            apply_document_access(
                invoice,
                gcs_field="evidence_gcs_uri",
                allow_financial=allow_pdfs,
                signed_url_provider=_signed_url if allow_pdfs else None,
            )
            for invoice in service.list_invoices(tenant_id=tenant_id, limit=limit)
        ]
        return {"invoices": invoices}

    @app.get("/dashboard/virtual-controller/invoices/{invoice_id}/lines")
    def vc_dashboard_invoice_lines(
        invoice_id: str,
        tenant_id: str,
        actor_id: str,
        limit: int | None = None,
    ) -> dict:
        user = _require_vc_dashboard_user(actor_id, tenant_id)
        _require_dashboard_action("vc_dashboard_invoice_lines_view", user)
        service = app.state.vc_dashboard_service
        lines = service.list_invoice_lines(
            tenant_id=tenant_id,
            invoice_id=invoice_id,
            limit=limit,
        )
        return {"invoice_id": invoice_id, "lines": lines}

    @app.get("/dashboard/virtual-controller/statements")
    def vc_dashboard_statements(
        tenant_id: str,
        actor_id: str,
        site_id: str | None = None,
        limit: int | None = None,
    ) -> dict:
        user = _require_vc_dashboard_user(actor_id, tenant_id)
        _require_dashboard_action("vc_dashboard_statements_view", user)
        service = app.state.vc_dashboard_service
        config_site_id = _resolve_config_site_id(user, site_id)
        config = service.resolve_effective_config(tenant_id, config_site_id)
        allow_pdfs = _allow_financial_pdfs(user, config)
        ttl_seconds = service.signed_url_ttl_seconds(config)

        def _signed_url(uri: str) -> str:
            return service.signed_url(uri, ttl_seconds)

        statements = [
            apply_document_access(
                statement,
                gcs_field="gcs_uri",
                allow_financial=allow_pdfs,
                signed_url_provider=_signed_url if allow_pdfs else None,
            )
            for statement in service.list_statements(tenant_id=tenant_id, limit=limit)
        ]
        return {"statements": statements}

    @app.get("/dashboard/virtual-controller/statements/{statement_document_id}/refs")
    def vc_dashboard_statement_refs(
        statement_document_id: str,
        tenant_id: str,
        actor_id: str,
        site_id: str | None = None,
        limit: int | None = None,
    ) -> dict:
        user = _require_vc_dashboard_user(actor_id, tenant_id)
        _require_dashboard_action("vc_dashboard_statement_refs_view", user)
        service = app.state.vc_dashboard_service
        config_site_id = _resolve_config_site_id(user, site_id)
        config = service.resolve_effective_config(tenant_id, config_site_id)
        allow_pdfs = _allow_financial_pdfs(user, config)
        ttl_seconds = service.signed_url_ttl_seconds(config)

        def _signed_url(uri: str) -> str:
            return service.signed_url(uri, ttl_seconds)

        refs = [
            apply_document_access(
                ref,
                gcs_field="evidence_gcs_uri",
                allow_financial=allow_pdfs,
                signed_url_provider=_signed_url if allow_pdfs else None,
            )
            for ref in service.list_statement_refs(
                tenant_id=tenant_id,
                statement_document_id=statement_document_id,
                limit=limit,
            )
        ]
        return {"statement_document_id": statement_document_id, "refs": refs}

    @app.get("/dashboard/virtual-controller/tasks")
    def vc_dashboard_tasks(
        tenant_id: str,
        actor_id: str,
        site_id: str | None = None,
        status: str | None = None,
        limit: int | None = None,
    ) -> dict:
        user = _require_vc_dashboard_user(actor_id, tenant_id)
        _require_dashboard_action("vc_dashboard_tasks_view", user)
        service = app.state.vc_dashboard_service
        site_ids = _resolve_site_filter(user, site_id)
        if site_ids is not None and not site_ids:
            return {"tasks": []}
        statuses = _parse_filter_list(status)
        config_site_id = _resolve_config_site_id(user, site_id)
        config = service.resolve_effective_config(tenant_id, config_site_id)
        allow_pdfs = _allow_financial_pdfs(user, config)
        ttl_seconds = service.signed_url_ttl_seconds(config)

        def _signed_url(uri: str) -> str:
            return service.signed_url(uri, ttl_seconds)

        tasks = [
            _sanitize_task_payload(
                task,
                allow_financial=allow_pdfs,
                signed_url_provider=_signed_url if allow_pdfs else None,
            )
            for task in service.list_tasks(
                tenant_id=tenant_id,
                site_ids=site_ids,
                statuses=statuses,
                limit=limit,
            )
        ]
        return {"tasks": tasks}

    @app.get("/dashboard/virtual-controller/alerts")
    def vc_dashboard_alerts(
        tenant_id: str,
        actor_id: str,
        site_id: str | None = None,
        severity: str | None = None,
        limit: int | None = None,
    ) -> dict:
        user = _require_vc_dashboard_user(actor_id, tenant_id)
        _require_dashboard_action("vc_dashboard_alerts_view", user)
        service = app.state.vc_dashboard_service
        site_ids = _resolve_site_filter(user, site_id)
        if site_ids is not None and not site_ids:
            return {"alerts": []}
        severities = _parse_filter_list(severity)
        config_site_id = _resolve_config_site_id(user, site_id)
        config = service.resolve_effective_config(tenant_id, config_site_id)
        allow_pdfs = _allow_financial_pdfs(user, config)
        ttl_seconds = service.signed_url_ttl_seconds(config)

        def _signed_url(uri: str) -> str:
            return service.signed_url(uri, ttl_seconds)

        alerts = [
            _sanitize_alert_payload(
                alert,
                allow_financial=allow_pdfs,
                signed_url_provider=_signed_url if allow_pdfs else None,
            )
            for alert in service.list_alerts(
                tenant_id=tenant_id,
                site_ids=site_ids,
                severities=severities,
                limit=limit,
            )
        ]
        return {"alerts": alerts}

    @app.post("/dashboard/virtual-controller/tasks/{task_id}/ack")
    def vc_dashboard_task_ack(
        task_id: str,
        tenant_id: str,
        actor_id: str,
    ) -> dict:
        user = _require_vc_dashboard_user(actor_id, tenant_id)
        _require_dashboard_action("vc_dashboard_task_ack", user)
        service = app.state.vc_dashboard_service
        task = service.get_task(tenant_id=tenant_id, task_id=task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        _require_task_site_access(user, task.get("site_id"))
        _require_task_role(user, task.get("assigned_role"))
        current_status = str(task.get("status") or "")
        updated_status = current_status
        if current_status == "open":
            updated_status = "in_progress"
            service.update_task_status(
                tenant_id=tenant_id,
                task_id=task_id,
                status=updated_status,
                updated_at=datetime.now(timezone.utc),
            )
        service.log_task_action(
            tenant_id=tenant_id,
            task=task,
            action_type="task.acknowledged",
            actor_user_id=user.user_id,
            actor_roles=user.roles,
            status_before=current_status,
            status_after=updated_status,
            occurred_at=datetime.now(timezone.utc),
        )
        return {"task_id": task_id, "status": updated_status, "acknowledged": True}

    @app.post("/dashboard/virtual-controller/tasks/{task_id}/approve")
    def vc_dashboard_task_approve(
        task_id: str,
        tenant_id: str,
        actor_id: str,
    ) -> dict:
        user = _require_vc_dashboard_user(actor_id, tenant_id)
        _require_dashboard_action("vc_dashboard_task_approve", user)
        service = app.state.vc_dashboard_service
        task = service.get_task(tenant_id=tenant_id, task_id=task_id)
        if not task:
            raise HTTPException(status_code=404, detail="Task not found")
        _require_task_site_access(user, task.get("site_id"))
        _require_task_approval_access(user, coerce_task_row(task).get("approver_roles"))
        updated_status = "resolved"
        service.update_task_status(
            tenant_id=tenant_id,
            task_id=task_id,
            status=updated_status,
            updated_at=datetime.now(timezone.utc),
            approval_required=False,
        )
        service.log_task_action(
            tenant_id=tenant_id,
            task=task,
            action_type="task.approved",
            actor_user_id=user.user_id,
            actor_roles=user.roles,
            status_before=str(task.get("status") or ""),
            status_after=updated_status,
            occurred_at=datetime.now(timezone.utc),
        )
        return {"task_id": task_id, "status": updated_status, "approved": True}

    @app.get("/action_hub/metrics")
    def action_hub_metrics(tenant_id: str, site_id: str | None = None) -> dict:
        metrics_service = app.state.metrics_service
        return metrics_service.collect(tenant_id=tenant_id, site_id=site_id)

    @app.get("/cadence/metrics")
    def cadence_metrics(tenant_id: str, site_id: str | None = None) -> dict:
        metrics_service = app.state.cadence_metrics_service
        return metrics_service.collect(tenant_id=tenant_id, site_id=site_id)

    @app.get("/onboarding/metrics")
    def onboarding_metrics(tenant_id: str, site_id: str | None = None) -> dict:
        metrics_service = app.state.onboarding_metrics_service
        return metrics_service.collect(tenant_id=tenant_id, site_id=site_id)

    @app.get("/cadence/forecast", response_class=HTMLResponse)
    def cadence_forecast_page() -> HTMLResponse:
        return HTMLResponse(render_forecast_page())

    @app.get("/cadence/forecast/context")
    def cadence_forecast_context(
        tenant_id: str,
        site_id: str,
        week_start: str | None = None,
    ) -> dict:
        service = app.state.forecast_service
        week_start_date = None
        if week_start:
            try:
                week_start_date = date.fromisoformat(week_start)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid week_start") from exc
        return service.build_context(
            tenant_id=tenant_id,
            site_id=site_id,
            week_start_date=week_start_date,
        )

    @app.post("/cadence/forecast/submit")
    async def cadence_forecast_submit(
        request: Request,
        tenant_id: str,
        site_id: str,
    ) -> dict:
        service = app.state.forecast_service
        payload = await request.json()
        actor_id = str(payload.get("actor_id") or "").strip()
        if not actor_id:
            raise HTTPException(status_code=400, detail="Missing actor_id")
        week_start_value = payload.get("week_start_date")
        if not isinstance(week_start_value, str):
            raise HTTPException(status_code=400, detail="Missing week_start_date")
        try:
            week_start_date = date.fromisoformat(week_start_value)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid week_start_date") from exc
        line_inputs = payload.get("lines")
        if not isinstance(line_inputs, list):
            raise HTTPException(status_code=400, detail="Missing lines")
        assumptions_text = payload.get("assumptions_text")
        idempotency_key = payload.get("idempotency_key")
        try:
            result = service.submit_forecast(
                tenant_id=tenant_id,
                site_id=site_id,
                actor_id=actor_id,
                week_start_date=week_start_date,
                line_inputs=line_inputs,
                assumptions_text=str(assumptions_text) if assumptions_text else None,
                idempotency_key=str(idempotency_key) if idempotency_key else None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result.as_dict()

    @app.post("/onboarding/run")
    async def onboarding_create_run(request: Request) -> dict:
        service = app.state.onboarding_service
        payload = await request.json()
        tenant_id = _require_str(payload, "tenant_id")
        created_by_user_id = _optional_str(payload.get("created_by_user_id"))
        onboarding_run_id = _optional_str(payload.get("onboarding_run_id"))
        idempotency_key = _optional_str(payload.get("idempotency_key"))
        step_names = payload.get("steps")
        if step_names is not None and not isinstance(step_names, list):
            raise HTTPException(status_code=400, detail="Invalid steps")
        result = service.create_run(
            tenant_id=tenant_id,
            created_by_user_id=created_by_user_id,
            onboarding_run_id=onboarding_run_id,
            step_names=step_names,
            idempotency_key=idempotency_key,
        )
        return result.as_dict()

    @app.post("/onboarding/run/step")
    async def onboarding_update_step(request: Request) -> dict:
        service = app.state.onboarding_service
        payload = await request.json()
        tenant_id = _require_str(payload, "tenant_id")
        onboarding_run_id = _require_str(payload, "onboarding_run_id")
        step_name = _require_str(payload, "step_name")
        status = _require_str(payload, "status")
        actor_id = _optional_str(payload.get("actor_id"))
        message = _optional_str(payload.get("message"))
        step_payload = payload.get("payload")
        if step_payload is not None and not isinstance(step_payload, dict):
            raise HTTPException(status_code=400, detail="Invalid payload")
        try:
            run = service.update_step_status(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                step_name=step_name,
                status=status,
                actor_id=actor_id,
                message=message,
                payload=step_payload,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"run": run.as_dict()}

    @app.post("/onboarding/run/artifact")
    async def onboarding_attach_artifact(request: Request) -> dict:
        service = app.state.onboarding_service
        payload = await request.json()
        tenant_id = _require_str(payload, "tenant_id")
        onboarding_run_id = _require_str(payload, "onboarding_run_id")
        artifact_type = _require_str(payload, "artifact_type")
        artifact = _require_mapping(payload, "artifact")
        actor_id = _optional_str(payload.get("actor_id"))
        try:
            run = service.attach_artifact(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                artifact_type=artifact_type,
                artifact=artifact,
                actor_id=actor_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"run": run.as_dict()}

    @app.post("/onboarding/run/complete")
    async def onboarding_complete_run(request: Request) -> dict:
        service = app.state.onboarding_service
        payload = await request.json()
        tenant_id = _require_str(payload, "tenant_id")
        onboarding_run_id = _require_str(payload, "onboarding_run_id")
        actor_id = _optional_str(payload.get("actor_id"))
        try:
            run = service.mark_completed(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                actor_id=actor_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"run": run.as_dict()}

    @app.post("/onboarding/tenant")
    async def onboarding_create_tenant(request: Request) -> dict:
        service = app.state.onboarding_service
        payload = await request.json()
        tenant_id = _require_str(payload, "tenant_id")
        actor_id = _optional_str(payload.get("actor_id"))
        display_name = _optional_str(payload.get("display_name"))
        onboarding_run_id = _optional_str(payload.get("onboarding_run_id"))
        result = service.create_tenant(
            tenant_id=tenant_id,
            display_name=display_name,
            actor_id=actor_id,
            onboarding_run_id=onboarding_run_id,
        )
        return result.as_dict()

    @app.post("/onboarding/site")
    async def onboarding_create_site(request: Request) -> dict:
        service = app.state.onboarding_service
        payload = await request.json()
        tenant_id = _require_str(payload, "tenant_id")
        site_id = _require_str(payload, "site_id")
        actor_id = _optional_str(payload.get("actor_id"))
        display_name = _optional_str(payload.get("display_name"))
        onboarding_run_id = _optional_str(payload.get("onboarding_run_id"))
        result = service.create_site(
            tenant_id=tenant_id,
            site_id=site_id,
            display_name=display_name,
            actor_id=actor_id,
            onboarding_run_id=onboarding_run_id,
        )
        return result.as_dict()

    @app.post("/onboarding/config/draft")
    async def onboarding_update_config(request: Request) -> dict:
        service = app.state.onboarding_service
        payload = await request.json()
        tenant_id = _require_str(payload, "tenant_id")
        site_id = _optional_str(payload.get("site_id"))
        actor_id = _optional_str(payload.get("actor_id"))
        onboarding_run_id = _optional_str(payload.get("onboarding_run_id"))
        config = _require_mapping(payload, "config")
        schema_ref = _optional_str(payload.get("schema_ref"))
        result = service.update_config_draft(
            tenant_id=tenant_id,
            site_id=site_id,
            config=config,
            schema_ref=schema_ref,
            actor_id=actor_id,
            onboarding_run_id=onboarding_run_id,
        )
        return result.as_dict()

    @app.post("/onboarding/gate/run")
    async def onboarding_run_gate(request: Request) -> dict:
        service = app.state.onboarding_service
        payload = await request.json()
        tenant_id = _require_str(payload, "tenant_id")
        site_id = _optional_str(payload.get("site_id"))
        onboarding_run_id = _optional_str(payload.get("onboarding_run_id"))
        gate_run_id = _optional_str(payload.get("gate_run_id"))
        actor_id = _optional_str(payload.get("actor_id"))
        status = _optional_str(payload.get("status"))
        report = payload.get("report")
        idempotency_key = _optional_str(payload.get("idempotency_key"))
        if status:
            if report is not None and not isinstance(report, dict):
                raise HTTPException(status_code=400, detail="Invalid report")
            result = service.run_gate(
                tenant_id=tenant_id,
                onboarding_run_id=onboarding_run_id,
                gate_run_id=gate_run_id,
                status=status,
                report=report,
                actor_id=actor_id,
                idempotency_key=idempotency_key,
            )
        else:
            if report is not None:
                raise HTTPException(status_code=400, detail="Report requires status")
            if not site_id:
                raise HTTPException(status_code=400, detail="Missing site_id for gate run")
            try:
                result = service.run_cleanroom_gate(
                    tenant_id=tenant_id,
                    site_id=site_id,
                    onboarding_run_id=onboarding_run_id,
                    gate_run_id=gate_run_id,
                    actor_id=actor_id,
                    idempotency_key=idempotency_key,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result.as_dict()

    @app.get("/onboarding/gate/report", response_class=HTMLResponse)
    def onboarding_gate_report(tenant_id: str, gate_run_id: str) -> HTMLResponse:
        service = app.state.onboarding_service
        gate_run = service.get_gate_run(tenant_id=tenant_id, gate_run_id=gate_run_id)
        if not gate_run:
            raise HTTPException(status_code=404, detail="Gate run not found")
        html = render_gate_report_html(gate_run.report)
        return HTMLResponse(html)

    @app.get("/onboarding/gate/report.json")
    def onboarding_gate_report_json(tenant_id: str, gate_run_id: str) -> dict:
        service = app.state.onboarding_service
        gate_run = service.get_gate_run(tenant_id=tenant_id, gate_run_id=gate_run_id)
        if not gate_run:
            raise HTTPException(status_code=404, detail="Gate run not found")
        return gate_run.as_dict()

    @app.post("/admin/bootstrap/invite")
    async def admin_bootstrap_invite(request: Request) -> dict:
        _require_bootstrap_auth(request)
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Payload must be a JSON object")
        tenant_id = _require_str(payload, "tenant_id")
        site_id = _require_str(payload, "site_id")
        roles_raw = payload.get("roles") or ["owner"]
        if isinstance(roles_raw, str):
            roles = [roles_raw]
        elif isinstance(roles_raw, list) and all(isinstance(item, str) for item in roles_raw):
            roles = roles_raw
        else:
            raise HTTPException(status_code=400, detail="roles must be a list of strings")
        created_by = _optional_str(payload.get("created_by")) or "bootstrap"
        token = _optional_str(payload.get("token"))

        identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
        if identity_store is None:
            raise HTTPException(status_code=503, detail="Identity store unavailable")

        if token is None:
            token = f"bootstrap-{tenant_id}-{site_id}-{int(time.time())}"
        try:
            invite = identity_store.issue_invite(
                token=token,
                tenant_id=tenant_id,
                roles=roles,
                site_ids=[site_id],
                created_by=created_by,
                single_use=True,
            )
        except InviteError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        bot_username = _resolve_bot_username() or "hospo_os_demo_bot"
        invite_link = f"https://t.me/{bot_username}?start={invite.token}"
        return {
            "invite_token": invite.token,
            "invite_link": invite_link,
            "roles": list(invite.roles),
            "site_ids": list(invite.site_ids),
            "expires_at": invite.expires_at.isoformat() if invite.expires_at else None,
            "single_use": invite.single_use,
        }

    def _require_provider_access(actor_id: str | None, tenant_id: str) -> None:
        if not actor_id:
            raise HTTPException(status_code=401, detail="Missing actor_id")
        identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
        if identity_store is None:
            raise HTTPException(status_code=503, detail="Identity store unavailable")
        binding = identity_store.lookup_binding(tenant_id, actor_id)
        if not binding:
            raise HTTPException(status_code=403, detail="Forbidden")
        user = UserContext(
            tenant_id=binding.tenant_id,
            user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=binding.active,
        )
        try:
            assert_role_allowed("onboarding_status_view", user)
        except RBACError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    def _filter_provider_tenants(actor_id: str | None) -> list[str]:
        if not actor_id:
            raise HTTPException(status_code=401, detail="Missing actor_id")
        identity_store = getattr(app.state.telegram_handler, "_identity_store", None)
        if identity_store is None:
            raise HTTPException(status_code=503, detail="Identity store unavailable")
        service = app.state.onboarding_service
        accessible: list[str] = []
        for tenant in service.list_tenants():
            binding = identity_store.lookup_binding(tenant.tenant_id, actor_id)
            if not binding:
                continue
            user = UserContext(
                tenant_id=binding.tenant_id,
                user_id=binding.hospo_user_id,
                roles=binding.roles,
                site_ids=binding.site_ids,
                active=binding.active,
            )
            try:
                assert_role_allowed("onboarding_status_view", user)
            except RBACError:
                continue
            accessible.append(tenant.tenant_id)
        if not accessible:
            raise HTTPException(status_code=403, detail="Forbidden")
        return accessible

    @app.get("/onboarding/status", response_class=HTMLResponse)
    def onboarding_status_view(actor_id: str | None = None) -> HTMLResponse:
        service = app.state.onboarding_service
        allowed_tenants = set(_filter_provider_tenants(actor_id))
        connector_status_store = app.state.onboarding_connector_status_store
        audit_log = getattr(service, "_audit_log", None)
        snapshots = [
            build_tenant_status_snapshot(
                tenant=tenant,
                gate_runs=service.list_gate_runs(tenant.tenant_id),
                connector_status_store=connector_status_store,
                audit_log=audit_log,
            )
            for tenant in service.list_tenants()
            if tenant.tenant_id in allowed_tenants
        ]
        html = render_onboarding_status_page(tenants=snapshots, actor_id=str(actor_id or ""))
        return HTMLResponse(html)

    @app.get("/onboarding/status/tenant/{tenant_id}", response_class=HTMLResponse)
    def onboarding_status_tenant(tenant_id: str, actor_id: str | None = None) -> HTMLResponse:
        service = app.state.onboarding_service
        _require_provider_access(actor_id, tenant_id)
        tenant = next(
            (item for item in service.list_tenants() if item.tenant_id == tenant_id),
            None,
        )
        if not tenant:
            raise HTTPException(status_code=404, detail="Tenant not found")
        connector_status_store = app.state.onboarding_connector_status_store
        audit_log = getattr(service, "_audit_log", None)
        snapshot = build_tenant_detail_snapshot(
            tenant=tenant,
            sites=service.list_sites(tenant_id),
            gate_runs=service.list_gate_runs(tenant_id),
            connector_status_store=connector_status_store,
            audit_log=audit_log,
        )
        html = render_tenant_detail_page(snapshot=snapshot, actor_id=str(actor_id or ""))
        return HTMLResponse(html)

    @app.get(
        "/onboarding/status/tenant/{tenant_id}/connector/{connector_key}",
        response_class=HTMLResponse,
    )
    def onboarding_status_connector(
        tenant_id: str,
        connector_key: str,
        actor_id: str | None = None,
    ) -> HTMLResponse:
        service = app.state.onboarding_service
        _require_provider_access(actor_id, tenant_id)
        if connector_key not in CONNECTOR_ORDER:
            raise HTTPException(status_code=404, detail="Connector not supported")
        connector_status_store = app.state.onboarding_connector_status_store
        audit_log = getattr(service, "_audit_log", None)
        snapshot = build_connector_detail_snapshot(
            tenant_id=tenant_id,
            connector_key=connector_key,
            gate_runs=service.list_gate_runs(tenant_id),
            connector_status_store=connector_status_store,
            audit_log=audit_log,
        )
        html = render_connector_detail_page(snapshot=snapshot, actor_id=str(actor_id or ""))
        return HTMLResponse(html)

    @app.post("/onboarding/activate")
    async def onboarding_activate(request: Request) -> dict:
        service = app.state.onboarding_service
        payload = await request.json()
        tenant_id = _require_str(payload, "tenant_id")
        actor_id = _optional_str(payload.get("actor_id"))
        onboarding_run_id = _optional_str(payload.get("onboarding_run_id"))
        site_ids = payload.get("site_ids")
        if site_ids is not None:
            if not isinstance(site_ids, list) or not all(
                isinstance(site_id, str) for site_id in site_ids
            ):
                raise HTTPException(status_code=400, detail="Invalid site_ids")
            site_ids = [site_id.strip() for site_id in site_ids if site_id.strip()]
        try:
            result = service.activate(
                tenant_id=tenant_id,
                actor_id=actor_id,
                onboarding_run_id=onboarding_run_id,
                site_ids=site_ids,
            )
        except ActivationBlockedError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return result.as_dict()

    return app


app = create_app()
