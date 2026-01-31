from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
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
    expires_at: datetime | None = None
    revoked: bool = False
    revoked_at: datetime | None = None
    revoked_by_user_id: str | None = None
    claimed_by: str | None = None
    claimed_at: datetime | None = None
    single_use: bool = True
    hospo_user_id: str | None = None

    @property
    def status(self) -> str:
        if self.revoked:
            return "REVOKED"
        if self.claimed_by:
            return "CLAIMED"
        return "OPEN"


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
        *,
        hospo_user_id: str | None = None,
        created_at: datetime | None = None,
        expires_at: datetime | None = None,
        ttl_minutes: int | None = None,
        single_use: bool = True,
    ) -> InviteToken:
        existing = self._invites.get(token)
        issued_at = created_at or datetime.now(timezone.utc)
        resolved_expires = expires_at
        if resolved_expires is None and ttl_minutes is not None:
            resolved_expires = issued_at + timedelta(minutes=ttl_minutes)
        if existing:
            expected_roles = tuple(roles)
            expected_sites = tuple(site_ids)
            if existing.tenant_id != tenant_id:
                raise InviteError("Invite token already exists")
            if existing.roles != expected_roles or existing.site_ids != expected_sites:
                raise InviteError("Invite token already exists")
            if existing.created_by != created_by or existing.single_use != single_use:
                raise InviteError("Invite token already exists")
            if hospo_user_id is not None and existing.hospo_user_id != hospo_user_id:
                raise InviteError("Invite token already exists")
            if created_at is not None and existing.created_at != created_at:
                raise InviteError("Invite token already exists")
            if expires_at is not None and existing.expires_at != expires_at:
                raise InviteError("Invite token already exists")
            if ttl_minutes is not None:
                expected_created_at = created_at or existing.created_at
                expected_expires = expected_created_at + timedelta(minutes=ttl_minutes)
                if existing.expires_at != expected_expires:
                    raise InviteError("Invite token already exists")
            return existing
        invite = InviteToken(
            token=token,
            tenant_id=tenant_id,
            roles=tuple(roles),
            site_ids=tuple(site_ids),
            created_by=created_by,
            created_at=issued_at,
            expires_at=resolved_expires,
            single_use=single_use,
            hospo_user_id=hospo_user_id,
        )
        self._invites[token] = invite
        return invite

    def revoke_invite(
        self,
        token: str,
        *,
        revoked_by_user_id: str | None = None,
        revoked_at: datetime | None = None,
    ) -> InviteToken:
        invite = self._invites.get(token)
        if not invite:
            raise InviteError("Invite token not found")
        if invite.revoked:
            return invite
        resolved_revoked_at = revoked_at or datetime.now(timezone.utc)
        updated = replace(
            invite,
            revoked=True,
            revoked_at=resolved_revoked_at,
            revoked_by_user_id=revoked_by_user_id,
        )
        self._invites[token] = updated
        return updated

    def get_invite(self, token: str) -> InviteToken | None:
        return self._invites.get(token)

    def lookup_binding(self, tenant_id: str, telegram_user_id: str) -> UserBinding | None:
        return self._bindings.get((tenant_id, telegram_user_id))

    def claim_invite(
        self,
        token: str,
        telegram_user_id: str,
        hospo_user_id: str | None = None,
        *,
        now: datetime | None = None,
        ttl_minutes: int | None = None,
    ) -> UserBinding:
        invite = self._invites.get(token)
        if not invite:
            raise InviteError("Invite token not found")
        if invite.revoked:
            raise InviteError("Invite token revoked")
        resolved_now = now or datetime.now(timezone.utc)
        resolved_expires = invite.expires_at
        if resolved_expires is None and ttl_minutes is not None:
            resolved_expires = invite.created_at + timedelta(minutes=ttl_minutes)
        if resolved_expires and resolved_now >= resolved_expires:
            raise InviteError("Invite token expired")
        if invite.claimed_by:
            if invite.claimed_by == telegram_user_id:
                existing = self._bindings.get((invite.tenant_id, telegram_user_id))
                if existing:
                    return existing
            elif invite.single_use:
                raise InviteError("Invite token already claimed")

        claimed_at = resolved_now
        updated = replace(invite, claimed_by=telegram_user_id, claimed_at=claimed_at)
        self._invites[token] = updated
        resolved_hospo_user_id = (
            hospo_user_id or invite.hospo_user_id or f"{invite.tenant_id}:{telegram_user_id}"
        )
        binding = UserBinding(
            tenant_id=invite.tenant_id,
            telegram_user_id=telegram_user_id,
            hospo_user_id=resolved_hospo_user_id,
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
