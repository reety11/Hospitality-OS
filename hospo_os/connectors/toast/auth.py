from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

import httpx

from hospo_os.connectors.toast.errors import ToastAuthConfigError, ToastAuthError
from hospo_os.connectors.toast.retry import call_with_retry
from hospo_os.onboarding.connectors import CONNECTOR_TOAST, ConnectorStatus, ConnectorStatusStore
from hospo_os.storage.secrets import GcpSecretManager, SecretManager

DEFAULT_TOAST_CLIENT_ID_ENV = "HOSPO_TOAST_CLIENT_ID"
DEFAULT_TOAST_CLIENT_SECRET_ENV = "HOSPO_TOAST_CLIENT_SECRET"
DEFAULT_TOAST_BASE_URL_ENV = "HOSPO_TOAST_API_BASE_URL"
DEFAULT_TOAST_BASE_URL = "https://ws-api.toasttab.com"
DEFAULT_TOAST_TOKEN_TTL_SECONDS = 3600


@dataclass(frozen=True)
class ToastAuthSettings:
    client_id: str
    client_secret: str
    base_url: str

    @classmethod
    def from_env(cls) -> "ToastAuthSettings":
        client_id = os.environ.get(DEFAULT_TOAST_CLIENT_ID_ENV, "").strip()
        client_secret = os.environ.get(DEFAULT_TOAST_CLIENT_SECRET_ENV, "").strip()
        base_url = os.environ.get(DEFAULT_TOAST_BASE_URL_ENV, DEFAULT_TOAST_BASE_URL).strip()
        return cls(client_id=client_id, client_secret=client_secret, base_url=base_url)

    def ensure_configured(self) -> None:
        if not self.client_id or not self.client_secret:
            raise ToastAuthConfigError(
                "Toast auth is not configured. Set HOSPO_TOAST_CLIENT_ID and HOSPO_TOAST_CLIENT_SECRET."
            )


@dataclass(frozen=True)
class ToastToken:
    access_token: str
    token_type: str
    expires_at: datetime

    @property
    def as_payload(self) -> dict[str, Any]:
        return {
            "access_token": self.access_token,
            "token_type": self.token_type,
            "expires_at": self.expires_at.isoformat(),
        }


class ToastAuthService:
    def __init__(
        self,
        *,
        settings: ToastAuthSettings,
        secret_manager: SecretManager | None = None,
        status_store: ConnectorStatusStore,
    ) -> None:
        self._settings = settings
        self._secret_manager = secret_manager or GcpSecretManager()
        self._status_store = status_store

    def connect(
        self,
        *,
        tenant_id: str,
        site_id: str,
        restaurant_guid: str,
        restaurant_external_id: str,
        now_utc: datetime | None = None,
    ) -> ConnectorStatus:
        now = now_utc or datetime.now(timezone.utc)
        token = self._login()
        payload: dict[str, Any] = {
            "client_id": self._settings.client_id,
            "client_secret": self._settings.client_secret,
            "base_url": self._settings.base_url,
            "access_token": token.access_token,
            "token_type": token.token_type,
            "expires_at": token.expires_at.isoformat(),
            "restaurant_guid": restaurant_guid,
            "restaurant_external_id": restaurant_external_id,
            "site_id": site_id,
        }
        secret = self._secret_manager.store(
            tenant_id=tenant_id,
            connector_name=CONNECTOR_TOAST,
            external_account_id=restaurant_guid,
            payload=payload,
            created_at=now,
        )
        status = ConnectorStatus(
            tenant_id=tenant_id,
            connector_name=CONNECTOR_TOAST,
            external_account_id=restaurant_guid,
            status="healthy",
            last_success_at=now,
            last_checked_at=now,
            failure_reason=None,
            secret_ref=secret.secret_ref,
            metadata={
                "site_id": site_id,
                "restaurant_external_id": restaurant_external_id,
            },
        )
        return self._status_store.upsert(status)

    def _login(self) -> ToastToken:
        self._settings.ensure_configured()
        url = f"{self._settings.base_url}/authentication/v1/authentication/login"
        payload = {
            "clientId": self._settings.client_id,
            "clientSecret": self._settings.client_secret,
            "userAccessType": "TOAST_MACHINE_CLIENT",
        }
        def _request() -> ToastToken:
            response = httpx.post(url, json=payload, timeout=20)
            response.raise_for_status()
            data = response.json()
            token = data.get("token") if isinstance(data, dict) else None
            if not isinstance(token, dict):
                raise ToastAuthError("Missing token in Toast auth response")
            access_token = str(token.get("accessToken") or "").strip()
            token_type = str(token.get("tokenType") or "Bearer").strip() or "Bearer"
            expires_in = token.get("expiresIn")
            try:
                ttl_seconds = int(expires_in)
            except (TypeError, ValueError):
                ttl_seconds = DEFAULT_TOAST_TOKEN_TTL_SECONDS
            if not access_token:
                raise ToastAuthError("Empty access token returned from Toast auth")
            expires_at = datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)
            return ToastToken(access_token=access_token, token_type=token_type, expires_at=expires_at)

        return call_with_retry(_request)


__all__ = [
    "DEFAULT_TOAST_BASE_URL",
    "DEFAULT_TOAST_BASE_URL_ENV",
    "DEFAULT_TOAST_CLIENT_ID_ENV",
    "DEFAULT_TOAST_CLIENT_SECRET_ENV",
    "ToastAuthService",
    "ToastAuthSettings",
    "ToastToken",
]
