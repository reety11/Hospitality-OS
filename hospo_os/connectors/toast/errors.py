from __future__ import annotations


class ToastConnectorError(RuntimeError):
    pass


class ToastAuthError(ToastConnectorError):
    pass


class ToastAuthConfigError(ToastAuthError):
    pass


class ToastApiError(ToastConnectorError):
    def __init__(self, message: str, *, status: int | None = None, headers: dict | None = None):
        super().__init__(message)
        self.status = status
        self.headers = headers or {}


__all__ = [
    "ToastApiError",
    "ToastAuthConfigError",
    "ToastAuthError",
    "ToastConnectorError",
]
