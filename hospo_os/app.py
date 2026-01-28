from datetime import date

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse

from hospo_os.action_hub.config import get_effective_config
from hospo_os.action_hub.metrics import ActionHubMetricsSources, build_action_hub_metrics_service
from hospo_os.action_hub.monitoring import log_webhook_ingest_failure
from hospo_os.action_hub.telegram_inbound import (
    TELEGRAM_SECRET_HEADER,
    TelegramWebhookAuthError,
    TelegramWebhookHandler,
    TelegramWebhookPayloadError,
    build_default_telegram_handler,
)
from hospo_os.auth.identity import IdentityStore
from hospo_os.cadence_engine.booking_pace import InMemoryBookingSnapshotStore
from hospo_os.cadence_engine.config import get_effective_cadence_config
from hospo_os.cadence_engine.forecast_ui import render_forecast_page
from hospo_os.cadence_engine.forecasting import (
    ForecastService,
    InMemoryForecastActualsStore,
    InMemoryForecastVersionStore,
)
from hospo_os.cadence_engine.metrics import (
    CadenceMetricsSources,
    InMemoryCadenceMetricsStore,
    build_cadence_metrics_service,
)
from hospo_os.cadence_engine.shift_report_prompter import CadencePromptLogStore
from hospo_os.cadence_engine.telegram_inbound import (
    CadenceTelegramWebhookAuthError,
    CadenceTelegramWebhookHandler,
    CadenceTelegramWebhookPayloadError,
    build_default_cadence_telegram_handler,
)


def create_app(
    *,
    telegram_handler: TelegramWebhookHandler | None = None,
    cadence_telegram_handler: CadenceTelegramWebhookHandler | None = None,
    forecast_service: ForecastService | None = None,
    cadence_prompt_log_store: CadencePromptLogStore | None = None,
) -> FastAPI:
    app = FastAPI(title="Hospo-OS", version="0.1.0")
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

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True, "agent": "cadence_engine"}

    @app.post("/integrations/telegram/webhook")
    async def telegram_webhook(
        request: Request,
        tenant_id: str,
        site_id: str | None = None,
    ) -> dict:
        secret = request.headers.get(TELEGRAM_SECRET_HEADER)
        payload = await request.json()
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

    @app.get("/action_hub/metrics")
    def action_hub_metrics(tenant_id: str, site_id: str | None = None) -> dict:
        metrics_service = app.state.metrics_service
        return metrics_service.collect(tenant_id=tenant_id, site_id=site_id)

    @app.get("/cadence/metrics")
    def cadence_metrics(tenant_id: str, site_id: str | None = None) -> dict:
        metrics_service = app.state.cadence_metrics_service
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

    return app


app = create_app()
