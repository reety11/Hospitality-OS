from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlencode, urlsplit, urlunsplit

DEFAULT_DASHBOARD_URL = os.environ.get("HOSPO_DASHBOARD_URL", "https://hospo-os.local/dashboard")
HISTORY_PATH = "action-hub/history"
DEFAULT_UNDO_WINDOW_MINUTES = 10


@dataclass(frozen=True)
class HistoryLinkSettings:
    include_web_history_links: bool
    undo_window_minutes: int


def history_settings_from_policy(policy: Mapping[str, Any]) -> HistoryLinkSettings:
    inbox = policy.get("alerts_inbox") if isinstance(policy, Mapping) else None
    inbox = inbox if isinstance(inbox, Mapping) else {}
    include_links = bool(inbox.get("include_web_history_links", True))
    undo_window = _safe_int(inbox.get("undo_window_minutes"), DEFAULT_UNDO_WINDOW_MINUTES)
    undo_window = max(0, undo_window)
    return HistoryLinkSettings(
        include_web_history_links=include_links,
        undo_window_minutes=undo_window,
    )


def build_task_history_link(
    *,
    task_id: str,
    tenant_id: str,
    site_id: str | None,
    base_url: str | None = None,
) -> str:
    return _build_history_link(
        kind="task",
        object_id=task_id,
        tenant_id=tenant_id,
        site_id=site_id,
        base_url=base_url,
    )


def build_alert_history_link(
    *,
    alert_id: str,
    tenant_id: str,
    site_id: str | None,
    base_url: str | None = None,
) -> str:
    return _build_history_link(
        kind="alert",
        object_id=alert_id,
        tenant_id=tenant_id,
        site_id=site_id,
        base_url=base_url,
    )


def _build_history_link(
    *,
    kind: str,
    object_id: str,
    tenant_id: str,
    site_id: str | None,
    base_url: str | None,
) -> str:
    base = base_url or DEFAULT_DASHBOARD_URL
    split = urlsplit(base)
    base_path = split.path.rstrip("/")
    history_path = f"{base_path}/{HISTORY_PATH}" if base_path else f"/{HISTORY_PATH}"
    if not history_path.startswith("/"):
        history_path = f"/{history_path}"
    params = {
        "kind": kind,
        "id": object_id,
        "tenant_id": tenant_id,
        "site_id": site_id,
    }
    query = urlencode({key: value for key, value in params.items() if value})
    if split.query:
        query = f"{split.query}&{query}" if query else split.query
    return urlunsplit((split.scheme, split.netloc, history_path, query, split.fragment))


def _safe_int(value: Any, default: int) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except (TypeError, ValueError):
        return default
