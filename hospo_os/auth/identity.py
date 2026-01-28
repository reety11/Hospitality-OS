from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Iterable

from hospo_os.auth.rbac import normalize_role


class InviteError(RuntimeError):
    pass


class UnboundUserError(RuntimeError):
    pass


@dataclass(frozen=True)
class InviteToken:
    token: str
    tenant_id: str
    roles: tuple[str, ...]
    site_ids: tuple[str, ...]
    created_by: str
    created_at: datetime
    revoked: bool = False
    claimed_by: str | None = None
    claimed_at: datetime | None = None


@dataclass(frozen=True)
class UserBinding:
    tenant_id: str
    telegram_user_id: str
    hospo_user_id: str
    roles: tuple[str, ...]
    site_ids: tuple[str, ...]
    active: bool


class IdentityStore:
    def __init__(self) -> None:
        self._invites: dict[str, InviteToken] = {}
        self._bindings: dict[tuple[str, str], UserBinding] = {}

    def issue_invite(
        self,
        token: str,
        tenant_id: str,
        roles: Iterable[str],
        site_ids: Iterable[str],
        created_by: str,
    ) -> InviteToken:
        if token in self._invites:
            raise InviteError("Invite token already exists")
        invite = InviteToken(
            token=token,
            tenant_id=tenant_id,
            roles=tuple(roles),
            site_ids=tuple(site_ids),
            created_by=created_by,
            created_at=datetime.now(timezone.utc),
        )
        self._invites[token] = invite
        return invite

    def revoke_invite(self, token: str) -> InviteToken:
        invite = self._invites.get(token)
        if not invite:
            raise InviteError("Invite token not found")
        if invite.revoked:
            return invite
        updated = replace(invite, revoked=True)
        self._invites[token] = updated
        return updated

    def claim_invite(self, token: str, telegram_user_id: str, hospo_user_id: str) -> UserBinding:
        invite = self._invites.get(token)
        if not invite:
            raise InviteError("Invite token not found")
        if invite.revoked:
            raise InviteError("Invite token revoked")
        if invite.claimed_by:
            raise InviteError("Invite token already claimed")

        claimed_at = datetime.now(timezone.utc)
        updated = replace(invite, claimed_by=telegram_user_id, claimed_at=claimed_at)
        self._invites[token] = updated
        binding = UserBinding(
            tenant_id=invite.tenant_id,
            telegram_user_id=telegram_user_id,
            hospo_user_id=hospo_user_id,
            roles=invite.roles,
            site_ids=invite.site_ids,
            active=True,
        )
        self._bindings[(invite.tenant_id, telegram_user_id)] = binding
        return binding

    def deactivate_user(self, tenant_id: str, telegram_user_id: str) -> UserBinding:
        binding = self._bindings.get((tenant_id, telegram_user_id))
        if not binding:
            raise UnboundUserError("User not bound")
        updated = UserBinding(
            tenant_id=binding.tenant_id,
            telegram_user_id=binding.telegram_user_id,
            hospo_user_id=binding.hospo_user_id,
            roles=binding.roles,
            site_ids=binding.site_ids,
            active=False,
        )
        self._bindings[(tenant_id, telegram_user_id)] = updated
        return updated

    def require_binding(self, tenant_id: str, telegram_user_id: str) -> UserBinding:
        binding = self._bindings.get((tenant_id, telegram_user_id))
        if not binding or not binding.active:
            raise UnboundUserError("User is not onboarded")
        return binding

    def find_first_by_role(
        self,
        *,
        tenant_id: str,
        role: str,
        site_id: str | None = None,
    ) -> UserBinding | None:
        normalized = normalize_role(role)
        for binding in self._bindings.values():
            if binding.tenant_id != tenant_id or not binding.active:
                continue
            if site_id and binding.site_ids and site_id not in binding.site_ids:
                continue
            role_set = {normalize_role(role) for role in binding.roles}
            if normalized in role_set:
                return binding
        return None

    def find_all_by_role(
        self,
        *,
        tenant_id: str,
        role: str,
        site_id: str | None = None,
    ) -> list[UserBinding]:
        normalized = normalize_role(role)
        matches: list[UserBinding] = []
        for binding in self._bindings.values():
            if binding.tenant_id != tenant_id or not binding.active:
                continue
            if site_id and binding.site_ids and site_id not in binding.site_ids:
                continue
            role_set = {normalize_role(role) for role in binding.roles}
            if normalized in role_set:
                matches.append(binding)
        return matches
