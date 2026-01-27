from fastapi import FastAPI, HTTPException, Request

from hospo_os.action_hub.telegram_inbound import (
    TELEGRAM_SECRET_HEADER,
    TelegramWebhookAuthError,
    TelegramWebhookHandler,
    TelegramWebhookPayloadError,
    build_default_telegram_handler,
)


def create_app(
    *,
    telegram_handler: TelegramWebhookHandler | None = None,
) -> FastAPI:
    app = FastAPI(title="Hospo-OS", version="0.1.0")
    handler = telegram_handler or build_default_telegram_handler()
    app.state.telegram_handler = handler

    @app.get("/healthz")
    def healthz() -> dict:
        return {"ok": True}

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
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except TelegramWebhookPayloadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


app = create_app()
