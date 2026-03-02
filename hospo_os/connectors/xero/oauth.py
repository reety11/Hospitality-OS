from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, MutableMapping
from urllib.parse import urlencode
from uuid import uuid4

from xero_python.accounting import AccountingApi
from xero_python.api_client import ApiClient
from xero_python.api_client.oauth2 import OAuth2Token, TokenApi
from xero_python.identity import IdentityApi

from hospo_os.connectors.xero.retry import call_with_retry
from hospo_os.onboarding.connectors import CONNECTOR_XERO, ConnectorStatus, ConnectorStatusStore
from hospo_os.storage.secrets import (
    GcpSecretManager,
    InMemorySecretManager,
    SecretManager,
    SecretRecord,
)

XERO_AUTH_URL = "https://login.xero.com/identity/connect/authorize"
DEFAULT_XERO_CLIENT_ID_ENV = "HOSPO_XERO_CLIENT_ID"
DEFAULT_XERO_CLIENT_SECRET_ENV = "HOSPO_XERO_CLIENT_SECRET"
DEFAULT_XERO_REDIRECT_URI_ENV = "HOSPO_XERO_REDIRECT_URI"
DEFAULT_XERO_SCOPES_ENV = "HOSPO_XERO_SCOPES"
DEFAULT_XERO_STATE_TTL_ENV = "HOSPO_XERO_STATE_TTL_SECONDS"

DEFAULT_XERO_SCOPES = (
    "openid",
    "profile",
    "email",
    "offline_access",
    "accounting.transactions",
    "accounting.settings",
    "accounting.contacts",
    "accounting.reports",
    "accounting.attachments",
)
DEFAULT_STATE_TTL_SECONDS = 600
XERO_TENANT_ID_KEY = "xero_tenant_id"
XERO_TENANT_ID_HEADER = "xero-tenant-id"
XERO_VAT_SUPPORTED = False


class XeroOAuthError(RuntimeError):
    pass


class XeroOAuthConfigError(XeroOAuthError):
    pass


class XeroOAuthStateError(XeroOAuthError):
    pass


class XeroOAuthTokenError(XeroOAuthError):
    pass


class XeroOAuthTenantError(XeroOAuthError):
    pass


@dataclass(frozen=True)
class XeroOAuthSettings:
    client_id: str
    client_secret: str
    redirect_uri: str
    scopes: tuple[str, ...] = DEFAULT_XERO_SCOPES
    state_ttl_seconds: int = DEFAULT_STATE_TTL_SECONDS

    @classmethod
    def from_env(cls) -> "XeroOAuthSettings":
        client_id = os.environ.get(DEFAULT_XERO_CLIENT_ID_ENV, "").strip()
        client_secret = os.environ.get(DEFAULT_XERO_CLIENT_SECRET_ENV, "").strip()
        redirect_uri = os.environ.get(DEFAULT_XERO_REDIRECT_URI_ENV, "").strip()
        scopes_raw = os.environ.get(DEFAULT_XERO_SCOPES_ENV)
        scopes = _coerce_scopes(scopes_raw) if scopes_raw else DEFAULT_XERO_SCOPES
        state_ttl = _coerce_int(
            os.environ.get(DEFAULT_XERO_STATE_TTL_ENV), DEFAULT_STATE_TTL_SECONDS
        )
        return cls(
            client_id=client_id,
            client_secret=client_secret,
            redirect_uri=redirect_uri,
            scopes=scopes,
            state_ttl_seconds=state_ttl,
        )

    def ensure_configured(self) -> None:
        if not self.client_id or not self.client_secret or not self.redirect_uri:
            raise XeroOAuthConfigError(
                "Xero OAuth is not configured. Set HOSPO_XERO_CLIENT_ID, "
                "HOSPO_XERO_CLIENT_SECRET, and HOSPO_XERO_REDIRECT_URI."
            )


@dataclass(frozen=True)
class XeroOAuthState:
    state: str
    tenant_id: str
    site_id: str | None
    external_account_id: str
    created_at: datetime
    expires_at: datetime


class XeroOAuthStateStore:
    def save(self, record: XeroOAuthState) -> None:
        raise NotImplementedError

    def consume(self, state: str, now_utc: datetime | None = None) -> XeroOAuthState | None:
        raise NotImplementedError


class InMemoryXeroOAuthStateStore(XeroOAuthStateStore):
    def __init__(self) -> None:
        self._records: dict[str, XeroOAuthState] = {}

    def save(self, record: XeroOAuthState) -> None:
        self._records[record.state] = record

    def consume(self, state: str, now_utc: datetime | None = None) -> XeroOAuthState | None:
        record = self._records.pop(state, None)
        if not record:
            return None
        now = now_utc or datetime.now(timezone.utc)
        if record.expires_at < now:
            return None
        return record


@dataclass(frozen=True)
class XeroOAuthResult:
    tenant_id: str
    external_account_id: str
    secret_ref: str
    expires_at: datetime | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "external_account_id": self.external_account_id,
            "secret_ref": self.secret_ref,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
        }


class XeroOAuthService:
    def __init__(
        self,
        *,
        settings: XeroOAuthSettings,
        state_store: XeroOAuthStateStore,
        secret_manager: SecretManager,
        status_store: ConnectorStatusStore,
    ) -> None:
        self._settings = settings
        self._state_store = state_store
        self._secret_manager = secret_manager
        self._status_store = status_store

    def start_auth(self, *, tenant_id: str, site_id: str | None = None) -> str:
        self._settings.ensure_configured()
        now = datetime.now(timezone.utc)
        cleaned_tenant_id = tenant_id.strip()
        if not cleaned_tenant_id:
            raise XeroOAuthError("tenant_id is required for Xero OAuth start")
        cleaned_site_id = site_id.strip() if site_id and site_id.strip() else None
        state_token = secrets.token_urlsafe(24)
        external_account_id = f"pending-{uuid4().hex}"
        expires_at = now + timedelta(seconds=self._settings.state_ttl_seconds)
        self._state_store.save(
            XeroOAuthState(
                state=state_token,
                tenant_id=cleaned_tenant_id,
                site_id=cleaned_site_id,
                external_account_id=external_account_id,
                created_at=now,
                expires_at=expires_at,
            )
        )
        self._status_store.upsert(
            ConnectorStatus(
                tenant_id=cleaned_tenant_id,
                connector_name=CONNECTOR_XERO,
                external_account_id=external_account_id,
                status="auth_pending",
                last_success_at=None,
                last_checked_at=now,
                failure_reason=None,
                secret_ref="",
                metadata={"vat_supported": XERO_VAT_SUPPORTED},
            )
        )
        return _build_authorize_url(self._settings, state_token)

    def handle_callback(self, *, code: str, state: str) -> XeroOAuthResult:
        self._settings.ensure_configured()
        now = datetime.now(timezone.utc)
        record = self._state_store.consume(state, now_utc=now)
        if record is None:
            raise XeroOAuthStateError("Invalid or expired OAuth state")
        token_payload = _exchange_authorization_code(self._settings, code=code)
        token_payload = _augment_token_payload(token_payload, now, refreshed=False)
        connections = _fetch_connections(self._settings, token_payload)
        selected_tenant_id = _select_tenant_id(connections)
        token_payload = dict(token_payload)
        token_payload[XERO_TENANT_ID_KEY] = selected_tenant_id
        secret = self._secret_manager.store(
            tenant_id=record.tenant_id,
            connector_name=CONNECTOR_XERO,
            external_account_id=selected_tenant_id,
            payload=token_payload,
            created_at=now,
        )
        status = ConnectorStatus(
            tenant_id=record.tenant_id,
            connector_name=CONNECTOR_XERO,
            external_account_id=selected_tenant_id,
            status="authenticated",
            last_success_at=now,
            last_checked_at=now,
            failure_reason=None,
            secret_ref=secret.secret_ref,
            metadata={"vat_supported": XERO_VAT_SUPPORTED},
        )
        self._status_store.upsert(status)
        return XeroOAuthResult(
            tenant_id=record.tenant_id,
            external_account_id=selected_tenant_id,
            secret_ref=secret.secret_ref,
            expires_at=_resolve_expires_at(token_payload),
        )

    def refresh_credentials(self, *, secret_ref: str) -> SecretRecord:
        self._settings.ensure_configured()
        now = datetime.now(timezone.utc)
        secret = self._secret_manager.fetch(secret_ref)
        token_payload = _normalize_token_payload(secret.payload)
        token_holder: MutableMapping[str, Mapping[str, Any]] = {"token": token_payload}
        api_client = ApiClient(
            oauth2_token_getter=lambda: token_holder["token"],
            oauth2_token_saver=lambda token: token_holder.__setitem__("token", token),
        )
        oauth2_token = OAuth2Token(
            client_id=self._settings.client_id, client_secret=self._settings.client_secret
        )
        _update_oauth2_token(oauth2_token, token_payload)
        refreshed = oauth2_token.refresh_access_token(api_client)
        if not refreshed:
            raise XeroOAuthTokenError("Refresh token missing or invalid")
        new_payload = _augment_token_payload(token_holder["token"], now, refreshed=True)
        tenant_id = token_payload.get(XERO_TENANT_ID_KEY)
        if tenant_id:
            new_payload[XERO_TENANT_ID_KEY] = tenant_id
        new_secret = self._secret_manager.store(
            tenant_id=secret.tenant_id,
            connector_name=secret.connector_name,
            external_account_id=secret.external_account_id,
            payload=new_payload,
            created_at=now,
        )
        existing = self._status_store.get(
            tenant_id=secret.tenant_id,
            connector_name=secret.connector_name,
            external_account_id=secret.external_account_id,
        )
        status_value = existing.status if existing else "authenticated"
        self._status_store.upsert(
            ConnectorStatus(
                tenant_id=secret.tenant_id,
                connector_name=secret.connector_name,
                external_account_id=secret.external_account_id,
                status=status_value,
                last_success_at=now,
                last_checked_at=now,
                failure_reason=None,
                secret_ref=new_secret.secret_ref,
                metadata={"vat_supported": XERO_VAT_SUPPORTED},
            )
        )
        return new_secret


def build_default_xero_oauth_service(
    *,
    connector_status_store: ConnectorStatusStore,
    secret_manager: SecretManager | None = None,
    state_store: XeroOAuthStateStore | None = None,
    settings: XeroOAuthSettings | None = None,
) -> XeroOAuthService:
    resolved_secret_manager = secret_manager
    if resolved_secret_manager is None:
        backend = os.environ.get("HOSPO_SECRET_MANAGER_BACKEND", "memory").strip().lower()
        if backend == "gcp":
            resolved_secret_manager = GcpSecretManager()
        elif backend == "memory":
            if os.environ.get("HOSPO_TELEGRAM_USE_REAL") or os.environ.get("HOSPO_GCS_USE_REAL"):
                raise RuntimeError(
                    "Secure secret manager required when using real Telegram/GCS. "
                    "Set HOSPO_SECRET_MANAGER_BACKEND=gcp."
                )
            resolved_secret_manager = InMemorySecretManager()
        else:
            raise RuntimeError(f"Unsupported HOSPO_SECRET_MANAGER_BACKEND: {backend}")
    return XeroOAuthService(
        settings=settings or XeroOAuthSettings.from_env(),
        state_store=state_store or InMemoryXeroOAuthStateStore(),
        secret_manager=resolved_secret_manager,
        status_store=connector_status_store,
    )


def build_xero_accounting_client(
    *,
    settings: XeroOAuthSettings,
    token_payload: Mapping[str, Any],
    xero_tenant_id: str | None = None,
) -> tuple[AccountingApi, str]:
    resolved_tenant_id = _resolve_xero_tenant_id(token_payload, xero_tenant_id=xero_tenant_id)
    api_client = _build_api_client(settings, token_payload)
    api_client.set_default_header(XERO_TENANT_ID_HEADER, resolved_tenant_id)
    return AccountingApi(api_client), resolved_tenant_id


def _build_authorize_url(settings: XeroOAuthSettings, state: str) -> str:
    scopes = " ".join(settings.scopes)
    params = {
        "response_type": "code",
        "client_id": settings.client_id,
        "redirect_uri": settings.redirect_uri,
        "scope": scopes,
        "state": state,
    }
    return f"{XERO_AUTH_URL}?{urlencode(params)}"


def _exchange_authorization_code(settings: XeroOAuthSettings, *, code: str) -> dict[str, Any]:
    api_client = ApiClient()
    token_api = TokenApi(api_client, settings.client_id, settings.client_secret)
    post_data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": settings.redirect_uri,
        "client_id": settings.client_id,
        "client_secret": settings.client_secret,
    }
    response, status, _headers = api_client.call_api(
        token_api.refresh_token_url,
        "POST",
        header_params={
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        post_params=post_data,
        auth_settings=None,
        _preload_content=False,
    )
    if status != 200:
        raise XeroOAuthTokenError(f"Token exchange failed with status={status}")
    token = token_api.parse_token_response(response)
    return _normalize_token_payload(token)


def _build_api_client(settings: XeroOAuthSettings, token_payload: Mapping[str, Any]) -> ApiClient:
    payload = _normalize_token_payload(token_payload)
    token_holder: MutableMapping[str, Mapping[str, Any]] = {"token": payload}
    api_client = ApiClient(
        oauth2_token_getter=lambda: token_holder["token"],
        oauth2_token_saver=lambda token: token_holder.__setitem__("token", token),
    )
    oauth2_token = OAuth2Token(client_id=settings.client_id, client_secret=settings.client_secret)
    _update_oauth2_token(oauth2_token, payload)
    api_client.configuration.oauth2_token = oauth2_token
    return api_client


def _fetch_connections(settings: XeroOAuthSettings, token_payload: Mapping[str, Any]) -> list[Any]:
    api_client = _build_api_client(settings, token_payload)
    identity_api = IdentityApi(api_client)
    connections = call_with_retry(identity_api.get_connections)
    return list(connections or [])


def fetch_xero_connections(
    *, settings: XeroOAuthSettings, token_payload: Mapping[str, Any]
) -> list[Any]:
    return _fetch_connections(settings, token_payload)


def _select_tenant_id(connections: list[Any]) -> str:
    if not connections:
        raise XeroOAuthTenantError("No Xero tenants returned for this connection")
    candidates = [conn for conn in connections if getattr(conn, "tenant_id", None)]
    if not candidates:
        raise XeroOAuthTenantError("Xero connections missing tenant_id")
    if len(candidates) == 1:
        return str(candidates[0].tenant_id)

    def _timestamp(value: datetime | None) -> float:
        if value is None:
            return 0.0
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.timestamp()

    selected = max(
        candidates,
        key=lambda conn: _timestamp(
            getattr(conn, "updated_date_utc", None) or getattr(conn, "created_date_utc", None)
        ),
    )
    return str(selected.tenant_id)


def _resolve_xero_tenant_id(
    token_payload: Mapping[str, Any], *, xero_tenant_id: str | None = None
) -> str:
    resolved = (xero_tenant_id or token_payload.get(XERO_TENANT_ID_KEY) or "").strip()
    if not resolved:
        raise XeroOAuthTenantError("xero_tenant_id is required for Accounting API calls")
    return resolved


def _update_oauth2_token(oauth2_token: OAuth2Token, token_payload: Mapping[str, Any]) -> None:
    payload = _normalize_token_payload(token_payload)
    scope = payload.get("scope")
    if isinstance(scope, (list, tuple)):
        scope_value = list(scope)
    elif isinstance(scope, str):
        scope_value = scope.split()
    else:
        scope_value = list(DEFAULT_XERO_SCOPES)
    try:
        oauth2_token.update_token(
            access_token=payload.get("access_token"),
            refresh_token=payload.get("refresh_token"),
            scope=scope_value,
            expires_in=int(payload.get("expires_in", 0)),
            token_type=payload.get("token_type", "Bearer"),
            expires_at=payload.get("expires_at"),
            id_token=payload.get("id_token"),
        )
    except TypeError as exc:
        raise XeroOAuthTokenError("OAuth2 token payload missing required fields") from exc


def _augment_token_payload(
    payload: Mapping[str, Any], now: datetime, *, refreshed: bool
) -> dict[str, Any]:
    updated = _normalize_token_payload(payload)
    if "expires_at" not in updated:
        expires_in = updated.get("expires_in")
        if expires_in is not None:
            try:
                updated["expires_at"] = int(now.timestamp()) + int(expires_in)
            except (TypeError, ValueError):
                pass
    updated["token_set_updated_at"] = now.isoformat()
    if refreshed:
        updated["last_refresh_at"] = now.isoformat()
    return updated


def _normalize_token_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    normalized = dict(payload)
    normalized.pop("token_set_updated_at", None)
    normalized.pop("last_refresh_at", None)
    normalized.pop("xero_tenant_id", None)
    normalized.pop("external_account_id", None)
    scope = normalized.get("scope")
    if isinstance(scope, str):
        normalized["scope"] = scope.split()
    return normalized


def _resolve_expires_at(payload: Mapping[str, Any]) -> datetime | None:
    value = payload.get("expires_at")
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    return None


def _coerce_scopes(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return DEFAULT_XERO_SCOPES
    cleaned = [token for token in raw.replace(",", " ").split() if token]
    return tuple(cleaned) if cleaned else DEFAULT_XERO_SCOPES


def _coerce_int(raw: str | None, default: int) -> int:
    if raw is None:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


__all__ = [
    "DEFAULT_XERO_CLIENT_ID_ENV",
    "DEFAULT_XERO_CLIENT_SECRET_ENV",
    "DEFAULT_XERO_REDIRECT_URI_ENV",
    "DEFAULT_XERO_SCOPES_ENV",
    "DEFAULT_XERO_STATE_TTL_ENV",
    "DEFAULT_XERO_SCOPES",
    "XERO_AUTH_URL",
    "XERO_TENANT_ID_HEADER",
    "XERO_TENANT_ID_KEY",
    "XeroOAuthError",
    "XeroOAuthConfigError",
    "XeroOAuthStateError",
    "XeroOAuthTokenError",
    "XeroOAuthTenantError",
    "XeroOAuthResult",
    "XeroOAuthService",
    "XeroOAuthSettings",
    "XeroOAuthState",
    "XeroOAuthStateStore",
    "InMemoryXeroOAuthStateStore",
    "build_xero_accounting_client",
    "build_default_xero_oauth_service",
    "fetch_xero_connections",
]
