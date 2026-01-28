from fastapi import FastAPI, HTTPException, Request

from hospo_os.action_hub.metrics import ActionHubMetricsSources, build_action_hub_metrics_service
from hospo_os.action_hub.monitoring import log_webhook_ingest_failure
from hospo_os.action_hub.telegram_inbound import (
    TELEGRAM_SECRET_HEADER,
    TelegramWebhookAuthError,
    TelegramWebhookHandler,
    TelegramWebhookPayloadError,
    build_default_telegram_handler,
)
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

    return app


app = create_app()
