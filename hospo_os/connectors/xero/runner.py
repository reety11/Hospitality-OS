from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from hospo_os.connectors.bq import shared_connector_table_ddls
from hospo_os.connectors.cursors import BigQueryConnectorCursorStore
from hospo_os.connectors.xero.backfill import (
    BigQueryXeroIndexStore,
    XeroApiBackfillClient,
    XeroBackfillRunResult,
    XeroBackfillService,
    resolve_xero_backfill_window,
)
from hospo_os.connectors.xero.bq import xero_connector_table_ddls
from hospo_os.connectors.xero.incremental import (
    XeroApiIncrementalClient,
    XeroIncrementalRunResult,
    XeroIncrementalSyncService,
)
from hospo_os.connectors.xero.oauth import XeroOAuthSettings
from hospo_os.config.loader import ConfigValidationError, load_json, require_config_dir
from hospo_os.onboarding.connectors import ConnectorStatus, ConnectorStatusStore
from hospo_os.storage import BigQueryAdapter
from hospo_os.storage.bq import dataset_name
from hospo_os.storage.bq_client_google import GoogleBigQueryClient
from hospo_os.storage.gcs import GoogleCloudGcsClient
from hospo_os.storage.secrets import GcpSecretManager, SecretManager
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES, virtual_controller_table_ddls

DEFAULT_BACKFILL_MONTHS_ENV = "HOSPO_XERO_BACKFILL_MONTHS"
DEFAULT_BACKFILL_MONTHS = 12


@dataclass(frozen=True)
class XeroConnectorContext:
    tenant_id: str
    secret_ref: str
    xero_tenant_id: str
    token_payload: Mapping[str, Any]
    status: ConnectorStatus


@dataclass(frozen=True)
class XeroConnectorConfig:
    include_tracking_categories: bool
    include_attachments: bool
    tracking_category_site_map: Sequence[Mapping[str, Any]]


def build_bigquery_adapter(project: str | None = None) -> BigQueryAdapter:
    resolved_project = project or os.environ.get("HOSPO_GCP_PROJECT")
    client = GoogleBigQueryClient(project=resolved_project)
    return BigQueryAdapter(client, project=resolved_project)


def apply_xero_connector_ddls(*, tenant_id: str, bq: BigQueryAdapter) -> dict[str, str]:
    dataset = dataset_name(tenant_id)
    _ensure_dataset(dataset=dataset, bq=bq)
    ddls = {}
    ddls.update(shared_connector_table_ddls(dataset))
    ddls.update(xero_connector_table_ddls(dataset))
    vc_ddls = virtual_controller_table_ddls(dataset)
    for name in ("bank_balance_snapshots", "vat_periods", "vat_snapshots"):
        if name in vc_ddls:
            ddls[name] = vc_ddls[name]
    for name, ddl in ddls.items():
        bq.query(ddl)
    return ddls


def run_xero_backfill(
    *,
    tenant_id: str,
    status_store: ConnectorStatusStore,
    secret_manager: SecretManager | None = None,
    months: int | None = None,
    now_utc: datetime | None = None,
) -> XeroBackfillRunResult:
    context = _resolve_context(
        tenant_id=tenant_id,
        status_store=status_store,
        secret_manager=secret_manager,
    )
    connector_config = _load_xero_connector_config(tenant_id)
    bq = build_bigquery_adapter()
    apply_xero_connector_ddls(tenant_id=tenant_id, bq=bq)

    gcs = GoogleCloudGcsClient()
    index_store = BigQueryXeroIndexStore(bq=bq)
    backfill_client = XeroApiBackfillClient(
        settings=XeroOAuthSettings.from_env(),
        token_payload=context.token_payload,
        xero_tenant_id=context.xero_tenant_id,
    )
    backfill_service = XeroBackfillService(
        client=backfill_client,
        index_store=index_store,
        gcs=gcs,
        include_tracking_categories=connector_config.include_tracking_categories,
        include_attachments=connector_config.include_attachments,
        tracking_category_site_map=connector_config.tracking_category_site_map,
    )
    resolved_months = _resolve_backfill_months(months)
    window = resolve_xero_backfill_window(months=resolved_months, now_utc=now_utc)
    result = backfill_service.run_backfill(tenant_id=tenant_id, window=window, now_utc=now_utc)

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


def run_xero_incremental(
    *,
    tenant_id: str,
    status_store: ConnectorStatusStore,
    secret_manager: SecretManager | None = None,
    site_id: str | None = None,
    now_utc: datetime | None = None,
) -> XeroIncrementalRunResult:
    context = _resolve_context(
        tenant_id=tenant_id,
        status_store=status_store,
        secret_manager=secret_manager,
    )
    connector_config = _load_xero_connector_config(tenant_id)
    bq = build_bigquery_adapter()
    apply_xero_connector_ddls(tenant_id=tenant_id, bq=bq)

    gcs = GoogleCloudGcsClient()
    index_store = BigQueryXeroIndexStore(bq=bq)
    cursor_store = BigQueryConnectorCursorStore(bq=bq)
    incremental_client = XeroApiIncrementalClient(
        settings=XeroOAuthSettings.from_env(),
        token_payload=context.token_payload,
        xero_tenant_id=context.xero_tenant_id,
    )
    incremental_service = XeroIncrementalSyncService(
        client=incremental_client,
        index_store=index_store,
        cursor_store=cursor_store,
        gcs=gcs,
        include_attachments=connector_config.include_attachments,
        tracking_category_site_map=connector_config.tracking_category_site_map,
    )
    result = incremental_service.run_incremental(
        tenant_id=tenant_id,
        site_id=site_id,
        now_utc=now_utc,
    )
    return result


def _resolve_context(
    *,
    tenant_id: str,
    status_store: ConnectorStatusStore,
    secret_manager: SecretManager | None,
) -> XeroConnectorContext:
    statuses = status_store.list_for_tenant(tenant_id)
    if not statuses:
        raise RuntimeError(f"No connector status found for tenant {tenant_id}")
    # Prefer authenticated/backfill_complete, otherwise most recent
    preferred = [s for s in statuses if s.connector_name == "xero"]
    if not preferred:
        raise RuntimeError(f"No Xero connector status found for tenant {tenant_id}")
    preferred.sort(key=lambda s: s.last_checked_at, reverse=True)
    status = preferred[0]
    manager = secret_manager or GcpSecretManager()
    secret = manager.fetch(status.secret_ref)
    token_payload = dict(secret.payload)
    xero_tenant_id = str(token_payload.get("xero_tenant_id") or status.external_account_id)
    if not xero_tenant_id:
        raise RuntimeError("Missing xero_tenant_id in token payload")
    return XeroConnectorContext(
        tenant_id=tenant_id,
        secret_ref=status.secret_ref,
        xero_tenant_id=xero_tenant_id,
        token_payload=token_payload,
        status=status,
    )


def _resolve_backfill_months(months: int | None) -> int:
    if months is not None:
        return months
    raw = os.environ.get(DEFAULT_BACKFILL_MONTHS_ENV)
    if not raw:
        return DEFAULT_BACKFILL_MONTHS
    try:
        value = int(raw)
        return value if value > 0 else DEFAULT_BACKFILL_MONTHS
    except (TypeError, ValueError):
        return DEFAULT_BACKFILL_MONTHS


def _load_xero_connector_config(tenant_id: str) -> XeroConnectorConfig:
    try:
        config_dir = require_config_dir()
        tenant_config = load_json(config_dir / "tenant_config.json")
    except ConfigValidationError:
        tenant_config = {}
    connectors = tenant_config.get("connectors", {}) if isinstance(tenant_config, Mapping) else {}
    xero_cfg = connectors.get("xero", {}) if isinstance(connectors, Mapping) else {}
    include_tracking = True
    include_attachments = True
    if isinstance(xero_cfg, Mapping):
        include_tracking = bool(xero_cfg.get("include_tracking_categories", True))
        include_attachments = bool(xero_cfg.get("include_attachments", True))
        tracking_map = xero_cfg.get("tracking_category_site_map", [])
    else:
        tracking_map = []
    if not isinstance(tracking_map, Sequence) or isinstance(tracking_map, (str, bytes)):
        tracking_map = []
    return XeroConnectorConfig(
        include_tracking_categories=include_tracking,
        include_attachments=include_attachments,
        tracking_category_site_map=tracking_map,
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
    "apply_xero_connector_ddls",
    "build_bigquery_adapter",
    "run_xero_backfill",
    "run_xero_incremental",
]
