from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


class RBACError(RuntimeError):
    pass


@dataclass(frozen=True)
class UserContext:
    tenant_id: str
    user_id: str
    roles: tuple[str, ...]
    site_ids: tuple[str, ...]
    active: bool = True


# Minimal action-to-role mapping for M0 enforcement.
_ACTION_ROLES: dict[str, tuple[str, ...]] = {
    "bind_chat": ("owner", "ops_director", "gm"),
    "bind_site_group": ("owner", "ops_director", "gm", "provider_onboarding_admin", "client_admin"),
    "invite_staff": ("owner", "ops_director", "gm", "provider_onboarding_admin", "client_admin"),
    "revoke_invite": ("owner", "ops_director", "gm", "provider_onboarding_admin", "client_admin"),
    "deactivate_user": ("owner", "ops_director", "gm", "provider_onboarding_admin", "client_admin"),
    "invoice_bulk_upload": ("owner", "finance"),
    "invoice_category_override": ("owner", "finance"),
    "onboarding_clarification_provider": ("provider_onboarding_admin",),
    "onboarding_clarification_client": ("client_admin",),
    "onboarding_status_view": ("provider_onboarding_admin",),
    "vc_dashboard_invoices_view": ("owner", "finance"),
    "vc_dashboard_invoice_lines_view": ("owner", "finance"),
    "vc_dashboard_statements_view": ("owner", "finance", "gm"),
    "vc_dashboard_statement_refs_view": ("owner", "finance", "gm"),
    "vc_dashboard_tasks_view": ("owner", "finance", "gm", "ops_director"),
    "vc_dashboard_alerts_view": ("owner", "finance", "gm", "ops_director"),
    "vc_dashboard_task_ack": ("owner", "finance", "gm", "ops_director"),
    "vc_dashboard_task_approve": ("owner", "finance", "ops_director"),
}


def normalize_role(role: str) -> str:
    return role.strip().lower().replace(" ", "_")


def is_role_allowed(action: str, roles: Iterable[str]) -> bool:
    required = _ACTION_ROLES.get(action, tuple())
    if not required:
        return False
    role_set = {normalize_role(role) for role in roles}
    return any(role in role_set for role in required)


def assert_role_allowed(action: str, user: UserContext) -> None:
    if not user.active:
        raise RBACError("User is inactive")
    if not is_role_allowed(action, user.roles):
        raise RBACError(f"User lacks permission for action '{action}'")
