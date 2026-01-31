from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from typing import Mapping, Sequence

from hospo_os.audit_log import AuditLogEntry, AuditLogStore
from hospo_os.onboarding.connectors import ConnectorStatus, ConnectorStatusStore
from hospo_os.onboarding.state_machine import OnboardingGateRun, SiteRecord, TenantRecord

CONNECTOR_ORDER = ("xero", "toast", "opentable", "email", "telegram")
CONNECTOR_LABELS = {
    "xero": "Xero",
    "toast": "Toast",
    "opentable": "OpenTable",
    "email": "Email",
    "telegram": "Telegram",
}

TELEGRAM_AUDIT_ACTIONS = (
    "bind_site_group",
    "onboarding_group_confirmed",
    "onboarding_group_invite_sent",
)
EMAIL_AUDIT_ACTIONS = ("webhook_ingest",)
CONNECTOR_AUDIT_ACTION = "onboarding_connector_health_check"


@dataclass(frozen=True)
class ConnectorSnapshot:
    key: str
    label: str
    status: str
    last_sync_at: datetime | None
    last_checked_at: datetime | None
    last_error: str | None


@dataclass(frozen=True)
class GateSnapshot:
    status: str
    completed_at: datetime | None
    gate_run_id: str | None


@dataclass(frozen=True)
class TenantStatusSnapshot:
    tenant_id: str
    display_name: str
    tenant_status: str
    gate: GateSnapshot
    connectors: Sequence[ConnectorSnapshot]


@dataclass(frozen=True)
class TenantDetailSnapshot:
    tenant: TenantStatusSnapshot
    sites: Sequence[SiteRecord]


@dataclass(frozen=True)
class ConnectorDetailSnapshot:
    tenant_id: str
    connector: ConnectorSnapshot
    gate: GateSnapshot
    audit_entries: Sequence[AuditLogEntry]
    status_records: Sequence[ConnectorStatus]


def build_tenant_status_snapshot(
    *,
    tenant: TenantRecord,
    gate_runs: Sequence[OnboardingGateRun],
    connector_status_store: ConnectorStatusStore | None,
    audit_log: AuditLogStore | None,
) -> TenantStatusSnapshot:
    gate = _latest_gate_snapshot(gate_runs)
    connector_statuses = (
        connector_status_store.list_for_tenant(tenant.tenant_id) if connector_status_store else []
    )
    connectors = [
        _build_connector_snapshot(
            tenant_id=tenant.tenant_id,
            connector_key=connector_key,
            gate=gate,
            connector_statuses=connector_statuses,
            audit_log=audit_log,
        )
        for connector_key in CONNECTOR_ORDER
    ]
    return TenantStatusSnapshot(
        tenant_id=tenant.tenant_id,
        display_name=tenant.display_name or tenant.tenant_id,
        tenant_status=tenant.status,
        gate=gate,
        connectors=connectors,
    )


def build_tenant_detail_snapshot(
    *,
    tenant: TenantRecord,
    sites: Sequence[SiteRecord],
    gate_runs: Sequence[OnboardingGateRun],
    connector_status_store: ConnectorStatusStore | None,
    audit_log: AuditLogStore | None,
) -> TenantDetailSnapshot:
    summary = build_tenant_status_snapshot(
        tenant=tenant,
        gate_runs=gate_runs,
        connector_status_store=connector_status_store,
        audit_log=audit_log,
    )
    return TenantDetailSnapshot(tenant=summary, sites=sites)


def build_connector_detail_snapshot(
    *,
    tenant_id: str,
    connector_key: str,
    gate_runs: Sequence[OnboardingGateRun],
    connector_status_store: ConnectorStatusStore | None,
    audit_log: AuditLogStore | None,
) -> ConnectorDetailSnapshot:
    gate = _latest_gate_snapshot(gate_runs)
    connector_statuses = (
        connector_status_store.list_for_tenant(tenant_id) if connector_status_store else []
    )
    connector = _build_connector_snapshot(
        tenant_id=tenant_id,
        connector_key=connector_key,
        gate=gate,
        connector_statuses=connector_statuses,
        audit_log=audit_log,
    )
    audit_entries = _list_connector_audit_entries(
        audit_log=audit_log,
        tenant_id=tenant_id,
        connector_key=connector_key,
    )
    status_records = [
        record for record in connector_statuses if record.connector_name == connector_key
    ]
    return ConnectorDetailSnapshot(
        tenant_id=tenant_id,
        connector=connector,
        gate=gate,
        audit_entries=audit_entries,
        status_records=status_records,
    )


def render_onboarding_status_page(
    *,
    tenants: Sequence[TenantStatusSnapshot],
    actor_id: str,
    base_path: str = "/onboarding/status",
) -> str:
    tenant_cards = "".join(
        _render_tenant_card(tenant, actor_id=actor_id, base_path=base_path) for tenant in tenants
    )
    empty_state = (
        '<p class="empty">No tenants available for this provider.</p>' if not tenants else ""
    )
    return _wrap_page(
        title="Onboarding Status",
        subtitle="Provider view across onboarding tenants and connectors.",
        body=f'<section class="grid">{empty_state}{tenant_cards}</section>',
    )


def render_tenant_detail_page(
    *,
    snapshot: TenantDetailSnapshot,
    actor_id: str,
    base_path: str = "/onboarding/status",
) -> str:
    tenant = snapshot.tenant
    connectors_table = _render_connector_table(
        tenant.connectors, actor_id=actor_id, tenant_id=tenant.tenant_id, base_path=base_path
    )
    site_rows = "".join(
        (
            f"<tr><td>{escape(site.site_id)}</td>"
            f"<td>{escape(site.display_name or site.site_id)}</td>"
            f"<td>{escape(site.status)}</td><td>{_format_dt(site.updated_at)}</td></tr>"
        )
        for site in snapshot.sites
    )
    site_empty = '<tr><td colspan=4 class="muted">No sites yet.</td></tr>'
    sites_table = (
        '<table class="table"><thead><tr><th>Site</th><th>Name</th>'
        "<th>Status</th><th>Updated</th></tr></thead>"
        f"<tbody>{site_rows or site_empty}</tbody></table>"
    )
    gate_block = _render_gate_summary(tenant.gate, tenant.tenant_id, actor_id, base_path)
    return _wrap_page(
        title=f"Tenant: {escape(tenant.display_name)}",
        subtitle=f"Tenant ID: {escape(tenant.tenant_id)}",
        body=(
            f'<section class="card">{gate_block}{connectors_table}</section>'
            f'<section class="card"><h2>Sites</h2>{sites_table}</section>'
            f'<a class="back-link" href="{base_path}?actor_id={escape(actor_id)}">'
            "Back to tenant list</a>"
        ),
    )


def render_connector_detail_page(
    *,
    snapshot: ConnectorDetailSnapshot,
    actor_id: str,
    base_path: str = "/onboarding/status",
) -> str:
    connector = snapshot.connector
    gate_block = _render_gate_summary(snapshot.gate, snapshot.tenant_id, actor_id, base_path)
    status_rows = "".join(
        _render_status_record_row(record)
        for record in sorted(
            snapshot.status_records, key=lambda item: item.last_checked_at, reverse=True
        )
    )
    status_empty = '<tr><td colspan=5 class="muted">No connector health records.</td></tr>'
    status_table = (
        '<table class="table"><thead><tr><th>Account</th><th>Status</th>'
        "<th>Last Check</th><th>Last Success</th><th>Failure Reason</th></tr></thead>"
        f"<tbody>{status_rows or status_empty}</tbody></table>"
    )
    audit_rows = "".join(_render_audit_row(entry) for entry in snapshot.audit_entries)
    audit_empty = '<tr><td colspan=4 class="muted">No audit entries.</td></tr>'
    audit_table = (
        '<table class="table"><thead><tr><th>Time</th><th>Action</th>'
        "<th>Status</th><th>Message</th></tr></thead>"
        f"<tbody>{audit_rows or audit_empty}</tbody></table>"
    )
    return _wrap_page(
        title=f"Connector: {escape(connector.label)}",
        subtitle=f"Tenant {escape(snapshot.tenant_id)}",
        body=(
            f'<section class="card">{gate_block}'
            f'<div class="connector-summary">{_render_connector_summary(connector)}</div>'
            f"<h2>Health Checks</h2>{status_table}"
            f"<h2>Recent Audit</h2>{audit_table}</section>"
            f'<a class="back-link" href="{base_path}/tenant/{escape(snapshot.tenant_id)}?'
            f'actor_id={escape(actor_id)}">Back to tenant</a>'
        ),
    )


def _latest_gate_snapshot(gate_runs: Sequence[OnboardingGateRun]) -> GateSnapshot:
    if not gate_runs:
        return GateSnapshot(status="not_run", completed_at=None, gate_run_id=None)
    latest = max(gate_runs, key=_gate_sort_key)
    return GateSnapshot(
        status=str(latest.status).lower(),
        completed_at=latest.completed_at or latest.started_at,
        gate_run_id=latest.gate_run_id,
    )


def _gate_sort_key(run: OnboardingGateRun) -> datetime:
    return run.completed_at or run.started_at


def _build_connector_snapshot(
    *,
    tenant_id: str,
    connector_key: str,
    gate: GateSnapshot,
    connector_statuses: Sequence[ConnectorStatus],
    audit_log: AuditLogStore | None,
) -> ConnectorSnapshot:
    label = CONNECTOR_LABELS.get(connector_key, connector_key.title())
    if connector_key in {"xero", "toast", "opentable"}:
        return _connector_from_health(
            tenant_id=tenant_id,
            connector_key=connector_key,
            label=label,
            connector_statuses=connector_statuses,
            audit_log=audit_log,
        )
    if connector_key == "telegram":
        return _connector_from_telegram(
            tenant_id=tenant_id,
            label=label,
            gate=gate,
            audit_log=audit_log,
        )
    if connector_key == "email":
        return _connector_from_email(
            tenant_id=tenant_id,
            label=label,
            audit_log=audit_log,
        )
    return ConnectorSnapshot(
        key=connector_key,
        label=label,
        status="unknown",
        last_sync_at=None,
        last_checked_at=None,
        last_error=None,
    )


def _connector_from_health(
    *,
    tenant_id: str,
    connector_key: str,
    label: str,
    connector_statuses: Sequence[ConnectorStatus],
    audit_log: AuditLogStore | None,
) -> ConnectorSnapshot:
    records = [record for record in connector_statuses if record.connector_name == connector_key]
    if not records:
        return ConnectorSnapshot(
            key=connector_key,
            label=label,
            status="missing",
            last_sync_at=None,
            last_checked_at=None,
            last_error="No status recorded",
        )
    latest = max(records, key=lambda record: record.last_checked_at)
    last_error = latest.failure_reason
    if not last_error and latest.status != "healthy":
        last_error = _latest_error_from_audit(
            audit_log=audit_log,
            tenant_id=tenant_id,
            connector_key=connector_key,
        )
    return ConnectorSnapshot(
        key=connector_key,
        label=label,
        status=latest.status,
        last_sync_at=latest.last_success_at,
        last_checked_at=latest.last_checked_at,
        last_error=last_error,
    )


def _connector_from_telegram(
    *,
    tenant_id: str,
    label: str,
    gate: GateSnapshot,
    audit_log: AuditLogStore | None,
) -> ConnectorSnapshot:
    status = "unknown"
    last_sync_at = None
    last_checked_at = None
    last_error = None
    if gate.gate_run_id and gate.status != "not_run":
        status = "healthy" if gate.status == "passed" else "unhealthy"
        last_checked_at = gate.completed_at
        last_sync_at = gate.completed_at
        if status != "healthy":
            last_error = "Gate check failed"
    audit_entries = _list_connector_audit_entries(
        audit_log=audit_log,
        tenant_id=tenant_id,
        connector_key="telegram",
    )
    if audit_entries:
        latest = audit_entries[0]
        if last_checked_at is None:
            last_checked_at = latest.created_at
            last_sync_at = latest.created_at
        if latest.status not in {"success", "needs_attention"}:
            last_error = latest.message or last_error
        if status == "unknown":
            status = "needs_attention" if latest.status == "needs_attention" else "configured"
    return ConnectorSnapshot(
        key="telegram",
        label=label,
        status=status,
        last_sync_at=last_sync_at,
        last_checked_at=last_checked_at,
        last_error=last_error,
    )


def _connector_from_email(
    *,
    tenant_id: str,
    label: str,
    audit_log: AuditLogStore | None,
) -> ConnectorSnapshot:
    audit_entries = _list_connector_audit_entries(
        audit_log=audit_log,
        tenant_id=tenant_id,
        connector_key="email",
    )
    last_entry = audit_entries[0] if audit_entries else None
    status = "missing" if last_entry is None else "configured"
    last_error = None
    if last_entry and last_entry.status != "success":
        last_error = last_entry.message
    return ConnectorSnapshot(
        key="email",
        label=label,
        status=status,
        last_sync_at=last_entry.created_at if last_entry else None,
        last_checked_at=last_entry.created_at if last_entry else None,
        last_error=last_error,
    )


def _latest_error_from_audit(
    *,
    audit_log: AuditLogStore | None,
    tenant_id: str,
    connector_key: str,
) -> str | None:
    if audit_log is None:
        return None
    entries = _list_connector_audit_entries(
        audit_log=audit_log,
        tenant_id=tenant_id,
        connector_key=connector_key,
    )
    for entry in entries:
        if entry.status == "failed":
            return entry.message or _payload_error(entry)
    return None


def _payload_error(entry: AuditLogEntry) -> str | None:
    value = entry.payload.get("failure_reason") if isinstance(entry.payload, Mapping) else None
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _list_connector_audit_entries(
    *,
    audit_log: AuditLogStore | None,
    tenant_id: str,
    connector_key: str,
) -> list[AuditLogEntry]:
    if audit_log is None:
        return []
    entries = [entry for entry in audit_log.list_all() if entry.tenant_id == tenant_id]
    filtered: list[AuditLogEntry] = []
    if connector_key in {"xero", "toast", "opentable"}:
        for entry in entries:
            if entry.action != CONNECTOR_AUDIT_ACTION:
                continue
            payload = entry.payload
            if not isinstance(payload, Mapping):
                continue
            connector_name = payload.get("connector_name")
            if connector_name == connector_key:
                filtered.append(entry)
    elif connector_key == "telegram":
        filtered = [entry for entry in entries if entry.action in TELEGRAM_AUDIT_ACTIONS]
    elif connector_key == "email":
        filtered = [entry for entry in entries if entry.action in EMAIL_AUDIT_ACTIONS]
    filtered.sort(key=lambda item: item.created_at, reverse=True)
    return filtered[:10]


def _render_tenant_card(tenant: TenantStatusSnapshot, *, actor_id: str, base_path: str) -> str:
    connectors_table = _render_connector_table(
        tenant.connectors, actor_id=actor_id, tenant_id=tenant.tenant_id, base_path=base_path
    )
    gate_block = _render_gate_summary(tenant.gate, tenant.tenant_id, actor_id, base_path)
    return (
        '<article class="card">'
        f'<div class="card-header"><div>'
        f"<h2>{escape(tenant.display_name)}</h2>"
        f'<p class="muted">Tenant ID: {escape(tenant.tenant_id)}</p>'
        "</div>"
        f'<a class="link-pill" href="{base_path}/tenant/{escape(tenant.tenant_id)}?'
        f'actor_id={escape(actor_id)}">View tenant</a></div>'
        f"{gate_block}{connectors_table}</article>"
    )


def _render_gate_summary(gate: GateSnapshot, tenant_id: str, actor_id: str, base_path: str) -> str:
    status_label, status_class = _status_badge(gate.status)
    gate_time = _format_dt(gate.completed_at)
    report_link = ""
    if gate.gate_run_id:
        report_link = (
            f'<a class="link-inline" href="/onboarding/gate/report?tenant_id='
            f'{escape(tenant_id)}&gate_run_id={escape(gate.gate_run_id)}">Gate report</a>'
        )
    return (
        '<div class="gate-row">'
        f'<span class="status {status_class}">Gate: {escape(status_label)}</span>'
        f'<span class="muted">Last run: {gate_time}</span>{report_link}</div>'
    )


def _render_connector_table(
    connectors: Sequence[ConnectorSnapshot],
    *,
    actor_id: str,
    tenant_id: str,
    base_path: str,
) -> str:
    rows = "".join(
        _render_connector_row(
            connector,
            actor_id=actor_id,
            tenant_id=tenant_id,
            base_path=base_path,
        )
        for connector in connectors
    )
    return (
        '<table class="table">'
        "<thead><tr><th>Connector</th><th>Status</th><th>Last sync</th>"
        "<th>Last error</th><th></th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _render_connector_row(
    connector: ConnectorSnapshot, *, actor_id: str, tenant_id: str, base_path: str
) -> str:
    status_label, status_class = _status_badge(connector.status)
    link = (
        f"{base_path}/tenant/{escape(tenant_id)}/connector/{escape(connector.key)}?"
        f"actor_id={escape(actor_id)}"
    )
    return (
        "<tr>"
        f"<td><a class=\"link-inline\" href=\"{link}\">{escape(connector.label)}</a></td>"
        f"<td><span class=\"status {status_class}\">{escape(status_label)}</span></td>"
        f"<td>{_format_dt(connector.last_sync_at)}</td>"
        f"<td>{escape(connector.last_error or '--')}</td>"
        f"<td><a class=\"link-inline\" href=\"{link}\">Troubleshoot</a></td>"
        "</tr>"
    )


def _render_connector_summary(connector: ConnectorSnapshot) -> str:
    status_label, status_class = _status_badge(connector.status)
    return (
        "<div class=\"connector-grid\">"
        f"<div><span class=\"label\">Status</span>"
        f"<span class=\"status {status_class}\">{escape(status_label)}</span></div>"
        f"<div><span class=\"label\">Last sync</span>"
        f"<span>{_format_dt(connector.last_sync_at)}</span></div>"
        f"<div><span class=\"label\">Last check</span>"
        f"<span>{_format_dt(connector.last_checked_at)}</span></div>"
        f"<div><span class=\"label\">Last error</span>"
        f"<span>{escape(connector.last_error or '--')}</span></div>"
        "</div>"
    )


def _render_status_record_row(record: ConnectorStatus) -> str:
    status_label, status_class = _status_badge(record.status)
    return (
        "<tr>"
        f"<td>{escape(record.external_account_id)}</td>"
        f"<td><span class=\"status {status_class}\">{escape(status_label)}</span></td>"
        f"<td>{_format_dt(record.last_checked_at)}</td>"
        f"<td>{_format_dt(record.last_success_at)}</td>"
        f"<td>{escape(record.failure_reason or '--')}</td>"
        "</tr>"
    )


def _render_audit_row(entry: AuditLogEntry) -> str:
    status_label, status_class = _status_badge(entry.status)
    return (
        "<tr>"
        f"<td>{_format_dt(entry.created_at)}</td>"
        f"<td>{escape(entry.action)}</td>"
        f"<td><span class=\"status {status_class}\">{escape(status_label)}</span></td>"
        f"<td>{escape(entry.message or '--')}</td>"
        "</tr>"
    )


def _status_badge(status: str) -> tuple[str, str]:
    normalized = status.lower() if status else "unknown"
    if normalized in {"passed", "healthy", "success"}:
        return "Healthy", "status-ok"
    if normalized in {"failed", "unhealthy", "error"}:
        return "Unhealthy", "status-bad"
    if normalized in {"needs_attention", "warning"}:
        return "Needs attention", "status-warn"
    if normalized in {"configured"}:
        return "Configured", "status-info"
    if normalized in {"missing", "not_run"}:
        return "Not connected", "status-muted"
    return "Unknown", "status-muted"


def _format_dt(value: datetime | None) -> str:
    if not value:
        return "--"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _wrap_page(*, title: str, subtitle: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang=\"en\">
  <head>
    <meta charset=\"utf-8\" />
    <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />
    <title>{escape(title)}</title>
    <style>
      @import url("https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,600&family=Space+Grotesk:wght@400;500;600;700&display=swap");

      :root {{
        --ink: #1b1f24;
        --muted: #5b6675;
        --bg: #f6f0e6;
        --panel: #fff8ee;
        --accent: #1f5b5f;
        --accent-soft: #d7e6e8;
        --line: #e3d7c7;
        --shadow: 0 18px 40px rgba(25, 24, 20, 0.12);
      }}

      * {{ box-sizing: border-box; }}

      body {{
        margin: 0;
        font-family: "Space Grotesk", sans-serif;
        background: radial-gradient(circle at top left, #fff6ea 0%, var(--bg) 55%, #efe4d4 100%);
        color: var(--ink);
        min-height: 100vh;
      }}

      header {{
        padding: 28px 20px 10px;
        max-width: 1100px;
        margin: 0 auto;
      }}

      h1 {{
        font-family: "Fraunces", serif;
        font-size: 30px;
        margin: 0 0 8px;
        letter-spacing: -0.5px;
      }}

      .subtitle {{
        margin: 0;
        color: var(--muted);
        font-size: 14px;
      }}

      main {{
        padding: 0 20px 40px;
        max-width: 1100px;
        margin: 0 auto;
      }}

      .grid {{
        display: grid;
        gap: 18px;
      }}

      .card {{
        background: var(--panel);
        border: 1px solid var(--line);
        border-radius: 18px;
        padding: 18px;
        box-shadow: var(--shadow);
      }}

      .card-header {{
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
        margin-bottom: 12px;
      }}

      h2 {{
        margin: 0 0 6px;
        font-size: 18px;
      }}

      .muted {{
        color: var(--muted);
        font-size: 12px;
      }}

      .empty {{
        color: var(--muted);
        background: #f9f3ea;
        border: 1px dashed var(--line);
        padding: 16px;
        border-radius: 12px;
      }}

      .link-pill {{
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 8px 14px;
        border-radius: 999px;
        border: 1px solid var(--accent-soft);
        background: #fff;
        color: var(--accent);
        text-decoration: none;
        font-size: 12px;
        font-weight: 600;
      }}

      .link-inline {{
        color: var(--accent);
        text-decoration: none;
        font-weight: 600;
        font-size: 12px;
      }}

      .table {{
        width: 100%;
        border-collapse: collapse;
        font-size: 12px;
      }}

      th, td {{
        text-align: left;
        padding: 10px 8px;
        border-bottom: 1px solid var(--line);
      }}

      th {{
        font-size: 11px;
        text-transform: uppercase;
        letter-spacing: 0.04em;
        color: var(--muted);
      }}

      .status {{
        display: inline-flex;
        align-items: center;
        padding: 4px 8px;
        border-radius: 999px;
        font-size: 11px;
        font-weight: 600;
      }}

      .status-ok {{
        background: #dff3e6;
        color: #1f6b3a;
      }}

      .status-bad {{
        background: #f9d6d0;
        color: #8e2c23;
      }}

      .status-warn {{
        background: #ffe8b3;
        color: #8a5b0a;
      }}

      .status-info {{
        background: #d9eef6;
        color: #21607a;
      }}

      .status-muted {{
        background: #ececec;
        color: #6b6b6b;
      }}

      .gate-row {{
        display: flex;
        flex-wrap: wrap;
        gap: 12px;
        align-items: center;
        margin-bottom: 12px;
      }}

      .connector-grid {{
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
        gap: 12px;
        margin-bottom: 18px;
      }}

      .label {{
        display: block;
        font-size: 11px;
        color: var(--muted);
        margin-bottom: 4px;
      }}

      .back-link {{
        display: inline-block;
        margin-top: 16px;
        color: var(--accent);
        text-decoration: none;
        font-weight: 600;
      }}

      @media (max-width: 720px) {{
        .card-header {{ flex-direction: column; align-items: flex-start; }}
        th, td {{ padding: 8px 6px; }}
      }}
    </style>
  </head>
  <body>
    <header>
      <h1>{escape(title)}</h1>
      <p class=\"subtitle\">{escape(subtitle)}</p>
    </header>
    <main>
      {body}
    </main>
  </body>
</html>"""
