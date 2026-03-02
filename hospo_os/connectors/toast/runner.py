from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping

from hospo_os.connectors.bq import shared_connector_table_ddls
from hospo_os.connectors.cursors import BigQueryConnectorCursorStore
from hospo_os.connectors.toast.auth import ToastAuthSettings, ToastAuthService
from hospo_os.connectors.toast.backfill import (
    BigQueryToastIndexStore,
    ToastBackfillConfigLoader,
    ToastBackfillRunResult,
    ToastBackfillService,
    ToastLabourService,
    ToastSiteConfigLoader,
    resolve_toast_backfill_window,
)
from hospo_os.connectors.toast.bq import toast_connector_table_ddls
from hospo_os.connectors.toast.client import ToastApiClient, ToastApiSettings
from hospo_os.connectors.toast.incremental import (
    ToastIncrementalRunResult,
    ToastIncrementalSyncService,
)
from hospo_os.onboarding.connectors import CONNECTOR_TOAST, ConnectorStatus, ConnectorStatusStore
from hospo_os.storage import BigQueryAdapter, GcpSecretManager, SecretManager, add_columns_ddls
from hospo_os.storage.bq import dataset_name
from hospo_os.storage.bq_client_google import GoogleBigQueryClient
from hospo_os.storage.gcs import GoogleCloudGcsClient
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES, virtual_controller_table_ddls


@dataclass(frozen=True)
class ToastConnectorContext:
    tenant_id: str
    site_id: str
    secret_ref: str
    token_payload: Mapping[str, Any]
    status: ConnectorStatus


def build_bigquery_adapter(project: str | None = None) -> BigQueryAdapter:
    resolved_project = project or os.environ.get("HOSPO_GCP_PROJECT")
    client = GoogleBigQueryClient(project=resolved_project)
    return BigQueryAdapter(client, project=resolved_project)


def apply_toast_connector_ddls(*, tenant_id: str, bq: BigQueryAdapter) -> dict[str, str]:
    dataset = dataset_name(tenant_id)
    _ensure_dataset(dataset=dataset, bq=bq)
    ddls: dict[str, str] = {}
    ddls.update(shared_connector_table_ddls(dataset))
    ddls.update(toast_connector_table_ddls(dataset))
    vc_ddls = virtual_controller_table_ddls(dataset)
    for name in ("sales_daily", "covers_daily"):
        if name in vc_ddls:
            ddls[name] = vc_ddls[name]
    for name, ddl in ddls.items():
        bq.query(ddl)
    for name in ("sales_daily", "covers_daily"):
        table = VIRTUAL_CONTROLLER_TABLES.get(name)
        if not table:
            continue
        for ddl in add_columns_ddls(table, dataset, table.fields):
            bq.query(ddl)
    return ddls


def run_toast_backfill(
    *,
    tenant_id: str,
    site_id: str,
    status_store: ConnectorStatusStore,
    secret_manager: SecretManager | None = None,
    days: int | None = None,
    now_utc: datetime | None = None,
) -> ToastBackfillRunResult:
    context = _resolve_context(
        tenant_id=tenant_id,
        site_id=site_id,
        status_store=status_store,
        secret_manager=secret_manager,
    )
    bq = build_bigquery_adapter()
    apply_toast_connector_ddls(tenant_id=tenant_id, bq=bq)

    gcs = GoogleCloudGcsClient()
    index_store = BigQueryToastIndexStore(bq=bq)
    site_loader = ToastSiteConfigLoader()
    site_config = site_loader.load(tenant_id, site_id)

    api_settings = _resolve_api_settings(context, restaurant_external_id=site_config.restaurant_external_id)
    client = ToastApiClient(settings=api_settings)
    backfill_service = ToastBackfillService(client=client, index_store=index_store, gcs=gcs)

    loader = ToastBackfillConfigLoader()
    resolved_days = days if days is not None else loader.load_days(tenant_id, site_id)
    window = resolve_toast_backfill_window(days=resolved_days, now_utc=now_utc)
    result = backfill_service.run_backfill(
        tenant_id=tenant_id,
        site_config=site_config,
        window=window,
        now_utc=now_utc,
    )

    labour_service = ToastLabourService(client=client, index_store=index_store)
    labour_count = labour_service.try_backfill(
        tenant_id=tenant_id,
        site_config=site_config,
        window=window,
    )
    if labour_count:
        updated_counts = dict(result.counts)
        updated_counts["labour_hours_daily"] = updated_counts.get("labour_hours_daily", 0) + labour_count
        result = ToastBackfillRunResult(
            tenant_id=result.tenant_id,
            run_id=result.run_id,
            window=result.window,
            raw_gcs_uris=result.raw_gcs_uris,
            counts=updated_counts,
            status=result.status,
            started_at=result.started_at,
            finished_at=result.finished_at,
        )

    status_store.upsert(
        ConnectorStatus(
            tenant_id=context.status.tenant_id,
            connector_name=context.status.connector_name,
            external_account_id=context.status.external_account_id,
            status="backfill_complete" if result.status == "success" else result.status,
            last_success_at=datetime.now(timezone.utc) if result.status == "success" else None,
            last_checked_at=datetime.now(timezone.utc),
            failure_reason=None if result.status == "success" else "backfill_failed",
            secret_ref=context.status.secret_ref,
            metadata=context.status.metadata,
        )
    )
    return result


def run_toast_incremental(
    *,
    tenant_id: str,
    site_id: str,
    status_store: ConnectorStatusStore,
    secret_manager: SecretManager | None = None,
    now_utc: datetime | None = None,
) -> ToastIncrementalRunResult:
    context = _resolve_context(
        tenant_id=tenant_id,
        site_id=site_id,
        status_store=status_store,
        secret_manager=secret_manager,
    )
    bq = build_bigquery_adapter()
    apply_toast_connector_ddls(tenant_id=tenant_id, bq=bq)

    gcs = GoogleCloudGcsClient()
    index_store = BigQueryToastIndexStore(bq=bq)
    cursor_store = BigQueryConnectorCursorStore(bq=bq)
    site_loader = ToastSiteConfigLoader()
    site_config = site_loader.load(tenant_id, site_id)

    api_settings = _resolve_api_settings(context, restaurant_external_id=site_config.restaurant_external_id)
    client = ToastApiClient(settings=api_settings)
    backfill_service = ToastBackfillService(client=client, index_store=index_store, gcs=gcs)
    incremental_service = ToastIncrementalSyncService(
        backfill=backfill_service,
        cursor_store=cursor_store,
    )
    return incremental_service.run_incremental(
        tenant_id=tenant_id,
        site_id=site_id,
        site_config=site_config,
        now_utc=now_utc,
    )


def _resolve_context(
    *,
    tenant_id: str,
    site_id: str,
    status_store: ConnectorStatusStore,
    secret_manager: SecretManager | None,
) -> ToastConnectorContext:
    statuses = status_store.list_for_tenant(tenant_id)
    candidates = [entry for entry in statuses if entry.connector_name == CONNECTOR_TOAST]
    if not candidates:
        raise RuntimeError(f"No Toast connector status found for tenant {tenant_id}")
    candidates.sort(key=lambda entry: entry.last_checked_at, reverse=True)
    status = candidates[0]
    manager = secret_manager or GcpSecretManager()
    secret = manager.fetch(status.secret_ref)
    token_payload = dict(secret.payload)
    token_payload = _refresh_if_needed(
        token_payload=token_payload,
        tenant_id=tenant_id,
        site_id=site_id,
        status=status,
        secret_manager=manager,
        status_store=status_store,
    )
    return ToastConnectorContext(
        tenant_id=tenant_id,
        site_id=site_id,
        secret_ref=status.secret_ref,
        token_payload=token_payload,
        status=status,
    )


def _refresh_if_needed(
    *,
    token_payload: Mapping[str, Any],
    tenant_id: str,
    site_id: str,
    status: ConnectorStatus,
    secret_manager: SecretManager,
    status_store: ConnectorStatusStore,
) -> Mapping[str, Any]:
    expires_at = _parse_expiry(token_payload.get("expires_at"))
    now = datetime.now(timezone.utc)
    if expires_at and expires_at > now + timedelta(seconds=60):
        return token_payload
    settings = ToastAuthSettings.from_env()
    service = ToastAuthService(settings=settings, secret_manager=secret_manager, status_store=status_store)
    restaurant_guid = str(token_payload.get("restaurant_guid") or status.external_account_id or "").strip()
    restaurant_external_id = str(token_payload.get("restaurant_external_id") or "").strip()
    if not restaurant_guid or not restaurant_external_id:
        return token_payload
    refreshed = service.connect(
        tenant_id=tenant_id,
        site_id=site_id,
        restaurant_guid=restaurant_guid,
        restaurant_external_id=restaurant_external_id,
    )
    secret = secret_manager.fetch(refreshed.secret_ref)
    return dict(secret.payload)


def _parse_expiry(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _resolve_api_settings(
    context: ToastConnectorContext, *, restaurant_external_id: str | None = None
) -> ToastApiSettings:
    payload = context.token_payload
    access_token = str(payload.get("access_token") or "").strip()
    token_type = str(payload.get("token_type") or "Bearer").strip() or "Bearer"
    base_url = str(payload.get("base_url") or ToastAuthSettings.from_env().base_url).strip()
    resolved_external = str(payload.get("restaurant_external_id") or "").strip()
    if not resolved_external and restaurant_external_id:
        resolved_external = restaurant_external_id
    return ToastApiSettings(
        base_url=base_url,
        access_token=access_token,
        token_type=token_type,
        restaurant_external_id=resolved_external or None,
    )


def _ensure_dataset(*, dataset: str, bq: BigQueryAdapter) -> None:
    project = bq.project
    qualified = f"{project}.{dataset}" if project else dataset
    location = (
        os.environ.get("HOSPO_BQ_LOCATION")
        or os.environ.get("BQ_LOCATION")
        or os.environ.get("BIGQUERY_LOCATION")
    )
    if location:
        ddl = f'CREATE SCHEMA IF NOT EXISTS `{qualified}` OPTIONS(location="{location}")'
    else:
        ddl = f"CREATE SCHEMA IF NOT EXISTS `{qualified}`"
    bq.query(ddl)


__all__ = [
    "apply_toast_connector_ddls",
    "build_bigquery_adapter",
    "run_toast_backfill",
    "run_toast_incremental",
]
