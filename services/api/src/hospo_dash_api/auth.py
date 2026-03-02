import os
import uuid
from dataclasses import dataclass
from typing import Any

import jwt
from fastapi import HTTPException
from fastapi.security.utils import get_authorization_scheme_param
from starlette.requests import Request
from starlette.status import HTTP_401_UNAUTHORIZED


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    tenant_id: str


def _require_uuid_str(value: Any, *, claim: str) -> str:
    if not isinstance(value, str) or not value:
        raise _unauthorized(f"Missing {claim} claim")

    try:
        uuid.UUID(value)
    except ValueError as exc:
        raise _unauthorized(f"Invalid {claim} claim") from exc

    return value


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=HTTP_401_UNAUTHORIZED, detail=detail)


def _get_dev_secret() -> str:
    secret = os.getenv("DEV_JWT_SECRET")
    if not secret:
        raise _unauthorized("DEV_JWT_SECRET is not set")
    return secret


def _decode_dev_jwt(token: str) -> dict[str, Any]:
    try:
        decoded = jwt.decode(token, _get_dev_secret(), algorithms=["HS256"])
        if not isinstance(decoded, dict):
            raise _unauthorized("Invalid token")
        return decoded
    except jwt.PyJWTError as exc:
        raise _unauthorized("Invalid token") from exc


def require_auth(request: Request) -> AuthContext:
    auth_header = request.headers.get("Authorization")
    scheme, token = get_authorization_scheme_param(auth_header)

    if scheme.lower() != "bearer" or not token:
        raise _unauthorized("Missing bearer token")

    claims = _decode_dev_jwt(token)
    user_id = _require_uuid_str(claims.get("user_id"), claim="user_id")
    tenant_id = _require_uuid_str(claims.get("tenant_id"), claim="tenant_id")

    return AuthContext(user_id=user_id, tenant_id=tenant_id)
