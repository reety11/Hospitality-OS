import os
from datetime import date, datetime, timezone
from typing import Any, Callable, Mapping

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from starlette.datastructures import UploadFile as StarletteUploadFile

from hospo_os.action_hub.config import get_effective_config
from hospo_os.action_hub.metrics import ActionHubMetricsSources, build_action_hub_metrics_service
from hospo_os.action_hub.monitoring import log_webhook_ingest_failure
from hospo_os.action_hub.telegram_inbound import (
    DEFAULT_TELEGRAM_BOT_TOKEN_ENV,
    TELEGRAM_SECRET_HEADER,
    TelegramWebhookAuthError,
    TelegramWebhookHandler,
    TelegramWebhookPayloadError,
    TelegramWebhookSettings,
    build_default_telegram_handler,
)
from hospo_os.action_hub.alerts import InMemoryAlertStore
from hospo_os.action_hub.attachments import AttachmentStore
from hospo_os.action_hub.candidates import InMemoryCandidateStore
from hospo_os.action_hub.messaging_bindings import InMemoryChatBindingStore
from hospo_os.action_hub.source_messages import InMemorySourceMessageStore
from hospo_os.action_hub.task_drafts import InMemoryTaskDraftStore
from hospo_os.action_hub.task_extraction import TaskDraftService, TaskExtractionSettings
from hospo_os.action_hub.tasks import InMemoryTaskMetaStore, InMemoryTaskStore
from hospo_os.action_hub.telegram_confirmation import DraftEditSessionStore
from hospo_os.action_hub.telegram_tasks import TaskUpdateSessionStore
from hospo_os.audit_log import InMemoryAuditLogStore
from hospo_os.auth.identity import IdentityStore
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
from hospo_os.cadence_engine.weekly_review_flow import (
    InMemoryWeeklyReviewSessionStore,
    InMemoryWeeklyReviewVersionStore,
    WeeklyReviewFlowService,
)
from hospo_os.cadence_engine.telegram_inbound import (
    CadenceTelegramWebhookAuthError,
    CadenceTelegramWebhookHandler,
    CadenceTelegramWebhookPayloadError,
    CadenceTelegramWebhookSettings,
    build_default_cadence_telegram_handler,
)
from hospo_os.connectors.xero.oauth import (
    XeroOAuthConfigError,
    XeroOAuthError,
    XeroOAuthService,
    XeroOAuthStateError,
    XeroOAuthTenantError,
    XeroOAuthTokenError,
    build_default_xero_oauth_service,
)
from hospo_os.event_log import InMemoryEventLogStore
from hospo_os.idempotency.store import IdempotencyStore
from hospo_os.llm.gemini import InMemoryLlmClient
from hospo_os.onboarding.cleanroom_gate import CleanroomGateRunner, render_gate_report_html
from hospo_os.onboarding.config import get_effective_onboarding_config
from hospo_os.onboarding.connectors import InMemoryConnectorStatusStore
from hospo_os.onboarding.metrics import (
    OnboardingMetricsSources,
    build_onboarding_metrics_service,
)
from hospo_os.onboarding.state_machine import (
    ActivationBlockedError,
    OnboardingService,
    build_default_onboarding_service,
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
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.client import InMemoryTelegramClient
from hospo_os.telegram.files import TelegramApiFileClient, TelegramFileClient
from hospo_os.agent_runs import InMemoryAgentRunStore
from hospo_os.onboarding.status_dashboard import (
    CONNECTOR_ORDER,
    build_connector_detail_snapshot,
    build_tenant_detail_snapshot,
    build_tenant_status_snapshot,
    render_connector_detail_page,
    render_onboarding_status_page,
    render_tenant_detail_page,
)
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
    shift_flow = getattr(cadence_handler, "_shift_report_flow", None)
    if shift_flow is not None:
        session_store = getattr(shift_flow, "_session_store", None)
        if session_store and session_store.peek(tenant_id, actor_id):
            return True
        section_store = getattr(shift_flow, "_section_store", None)
        if section_store and section_store.find_active_by_user(tenant_id, actor_id):
            return True
    weekly_flow = getattr(cadence_handler, "_weekly_review_flow", None)
    if weekly_flow is not None:
        session_store = getattr(weekly_flow, "_session_store", None)
        if session_store and session_store.peek(tenant_id, actor_id):
            return True
    forecast_service = getattr(cadence_handler, "_forecast_service", None)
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
    if command == "/weeklyreview":
        return True
    actor_id = _extract_actor_id(message)
    return _cadence_has_active_session(cadence_handler, tenant_id, actor_id)


def _build_shared_telegram_handlers() -> tuple[TelegramWebhookHandler, CadenceTelegramWebhookHandler]:
    settings = TelegramWebhookSettings.from_env()
    cadence_settings = CadenceTelegramWebhookSettings.from_env()
    bot_token = os.environ.get(DEFAULT_TELEGRAM_BOT_TOKEN_ENV)
    telegram_files: TelegramFileClient | None = None
    if bot_token:
        telegram_files = TelegramApiFileClient(bot_token)

    gcs = InMemoryGcsClient()
    identity_store = IdentityStore()
    chat_bindings = InMemoryChatBindingStore()
    audit_log = InMemoryAuditLogStore()
    event_store = InMemoryEventLogStore()
    telegram_client = InMemoryTelegramClient()
    group_invite_store = InMemoryGroupInviteStore()
    clarification_store = InMemoryClarificationStore()
    mapping_store = InMemoryMappingDecisionStore()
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
        bot_username=None,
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
    draft_store = InMemoryTaskDraftStore()
    candidate_store = InMemoryCandidateStore()
    task_store = InMemoryTaskStore()
    task_meta_store = InMemoryTaskMetaStore()
    alert_store = InMemoryAlertStore()
    edit_sessions = DraftEditSessionStore()
    task_update_sessions = TaskUpdateSessionStore()
    draft_service = TaskDraftService(
        llm_client=InMemoryLlmClient([]),
        draft_store=draft_store,
        agent_runs=InMemoryAgentRunStore(),
        audit_log=audit_log,
        settings=draft_settings,
        attachment_store=attachment_store,
    )
    org_memory_chunk_store = InMemoryOrgMemoryChunkStore()
    org_memory_embedding_store = InMemoryOrgMemoryEmbeddingStore()
    org_memory_retrieval_log = InMemoryOrgMemoryRetrievalLogStore()
    org_memory_retrieval = OrgMemoryRetrievalService(
        embedding_client=InMemoryEmbeddingClient(),
        embedding_store=org_memory_embedding_store,
        chunk_store=org_memory_chunk_store,
        retrieval_log_store=org_memory_retrieval_log,
    )
    org_memory_docs = InMemoryOrgMemoryDocumentStore()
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
        idempotency=IdempotencyStore(),
        source_messages=InMemorySourceMessageStore(),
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

    forecast_versions = InMemoryForecastVersionStore()
    forecast_actuals = InMemoryForecastActualsStore()
    forecast_service = ForecastService(
        version_store=forecast_versions,
        actuals_store=forecast_actuals,
        booking_snapshot_store=InMemoryBookingSnapshotStore(),
        approval_session_store=InMemoryForecastApprovalSessionStore(),
        identity_store=identity_store,
        telegram_client=telegram_client,
    )
    shift_report_flow = ShiftReportFlowService(
        report_store=InMemoryShiftReportStore(),
        section_store=InMemoryShiftReportSectionStore(),
        session_store=InMemoryShiftReportSessionStore(),
        telegram_client=telegram_client,
        identity_store=identity_store,
        audit_log=audit_log,
    )
    weekly_review_flow = WeeklyReviewFlowService(
        version_store=InMemoryWeeklyReviewVersionStore(),
        session_store=InMemoryWeeklyReviewSessionStore(),
        actuals_store=forecast_actuals,
        forecast_version_store=forecast_versions,
        identity_store=identity_store,
        telegram_client=telegram_client,
    )
    cadence_handler = CadenceTelegramWebhookHandler(
        settings=cadence_settings,
        gcs=gcs,
        idempotency=IdempotencyStore(),
        source_messages=InMemorySourceMessageStore(),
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
    app = FastAPI(title="Hospo-OS", version="0.1.0")
    if telegram_handler is None and cadence_telegram_handler is None:
        handler, cadence_handler = _build_shared_telegram_handlers()
    else:
        handler = telegram_handler or build_default_telegram_handler()
        cadence_handler = cadence_telegram_handler or build_default_cadence_telegram_handler()
    app.state.telegram_handler = handler
    app.state.cadence_telegram_handler = cadence_handler
    app.state.metrics_service = build_action_hub_metrics_service(
        sources=ActionHubMetricsSources(
            task_store=getattr(handler, "_task_store", None),
            candidate_store=getattr(handler, "_candidate_store", None),
            draft_store=getattr(handler, "_draft_store", None),
            audit_log=getattr(handler, "_audit_log", None),
        )
    )
    resolved_forecast_service = forecast_service or getattr(
        cadence_handler, "_forecast_service", None
    )
    if resolved_forecast_service is None:
        resolved_forecast_service = ForecastService(
            version_store=InMemoryForecastVersionStore(),
            actuals_store=InMemoryForecastActualsStore(),
            booking_snapshot_store=InMemoryBookingSnapshotStore(),
            identity_store=getattr(cadence_handler, "_identity_store", IdentityStore()),
            telegram_client=getattr(cadence_handler, "_telegram_client", None),
            cadence_config_provider=get_effective_cadence_config,
            effective_config_provider=get_effective_config,
        )
    app.state.forecast_service = resolved_forecast_service
    shift_flow = getattr(cadence_handler, "_shift_report_flow", None)
    weekly_review_flow = getattr(cadence_handler, "_weekly_review_flow", None)
    app.state.cadence_metrics_service = build_cadence_metrics_service(
        sources=CadenceMetricsSources(
            report_store=getattr(shift_flow, "_report_store", None),
            section_store=getattr(shift_flow, "_section_store", None),
            prompt_log_store=cadence_prompt_log_store,
            weekly_review_store=getattr(weekly_review_flow, "_version_store", None),
            forecast_version_store=getattr(resolved_forecast_service, "_version_store", None),
            forecast_actuals_store=getattr(resolved_forecast_service, "_actuals_store", None),
            metrics_store=InMemoryCadenceMetricsStore(),
            audit_log=getattr(cadence_handler, "_audit_log", None),
        )
    )
    resolved_onboarding_service = onboarding_service
    resolved_gate_runner = gate_runner
    connector_status_store = None
    if resolved_onboarding_service is None:
        connector_status_store = InMemoryConnectorStatusStore()
        resolved_gate_runner = gate_runner or CleanroomGateRunner(
            connector_status_store=connector_status_store,
            telegram_client=getattr(handler, "_telegram_client", None),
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
    onboarding_telegram = getattr(handler, "_onboarding_service", None)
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
                if getattr(cadence_handler, "_audit_log", None):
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
                if getattr(cadence_handler, "_audit_log", None):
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
                if getattr(cadence_handler, "_audit_log", None):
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
            if getattr(handler, "_audit_log", None):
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
            if getattr(handler, "_audit_log", None):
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
            if getattr(handler, "_audit_log", None):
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
            if getattr(cadence_handler, "_audit_log", None):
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
            if getattr(cadence_handler, "_audit_log", None):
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
            if getattr(cadence_handler, "_audit_log", None):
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
