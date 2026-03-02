from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any, Callable, Mapping, Protocol, cast
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

COMPANIES_HOUSE_API_BASE_URL = "https://api.company-information.service.gov.uk"
_DEFAULT_CH_MAX_RPS = 2.0
_DEFAULT_REQUEST_TIMEOUT_S = 30.0
_DEFAULT_LOCAL_CACHE_DIR = Path.home() / ".cache" / "hospo-dash" / "companieshouse"
_DEFAULT_CLOUD_RUN_CACHE_DIR = Path(tempfile.gettempdir()) / "hospo-dash" / "companieshouse"


class CompaniesHouseRequestError(RuntimeError):
    """Raised when a Companies House request fails or returns invalid JSON."""


class CompaniesHouseTransport(Protocol):
    def __call__(self, *, url: str, headers: Mapping[str, str], timeout_s: float) -> str: ...


def _default_transport(*, url: str, headers: Mapping[str, str], timeout_s: float) -> str:
    request = Request(url, method="GET", headers=dict(headers))
    with urlopen(request, timeout=timeout_s) as response:
        payload = cast(bytes, response.read())
    return payload.decode("utf-8")


def _read_positive_float(
    *,
    raw_value: str | None,
    default: float,
    env_name: str,
) -> float:
    if raw_value is None:
        return default
    try:
        parsed = float(raw_value)
    except ValueError as exc:
        raise ValueError(f"{env_name} must be a positive number") from exc
    if parsed <= 0:
        raise ValueError(f"{env_name} must be a positive number")
    return parsed


def resolve_companieshouse_cache_dir(*, environ: Mapping[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    configured = env.get("CH_CACHE_DIR")
    if configured:
        return Path(configured).expanduser()
    if env.get("K_SERVICE"):
        return _DEFAULT_CLOUD_RUN_CACHE_DIR
    return _DEFAULT_LOCAL_CACHE_DIR


class CompaniesHouseClient:
    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = COMPANIES_HOUSE_API_BASE_URL,
        cache_dir: Path | None = None,
        max_rps: float = _DEFAULT_CH_MAX_RPS,
        request_timeout_s: float = _DEFAULT_REQUEST_TIMEOUT_S,
        transport: CompaniesHouseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        normalized_key = api_key.strip()
        if not normalized_key:
            raise ValueError("api_key must not be empty")
        if not base_url:
            raise ValueError("base_url must not be empty")
        if max_rps <= 0:
            raise ValueError("max_rps must be positive")
        if request_timeout_s <= 0:
            raise ValueError("request_timeout_s must be positive")

        self._api_key = normalized_key
        self._base_url = base_url.rstrip("/")
        self._cache_dir = (cache_dir or resolve_companieshouse_cache_dir()).expanduser()
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._request_timeout_s = request_timeout_s
        self._min_interval_s = 1.0 / max_rps
        self._transport = transport or _default_transport
        self._sleep_fn = sleep_fn
        self._time_fn = time_fn
        self._last_request_at_s: float | None = None

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir

    @classmethod
    def from_env(
        cls,
        *,
        environ: Mapping[str, str] | None = None,
        transport: CompaniesHouseTransport | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> "CompaniesHouseClient":
        env = os.environ if environ is None else environ

        api_key = env.get("COMPANIES_HOUSE_API_KEY")
        if not api_key:
            raise ValueError("COMPANIES_HOUSE_API_KEY env var is required")

        max_rps = _read_positive_float(
            raw_value=env.get("CH_MAX_RPS"),
            default=_DEFAULT_CH_MAX_RPS,
            env_name="CH_MAX_RPS",
        )
        request_timeout_s = _read_positive_float(
            raw_value=env.get("CH_REQUEST_TIMEOUT_S"),
            default=_DEFAULT_REQUEST_TIMEOUT_S,
            env_name="CH_REQUEST_TIMEOUT_S",
        )
        return cls(
            api_key=api_key,
            base_url=env.get("CH_API_BASE_URL", COMPANIES_HOUSE_API_BASE_URL),
            cache_dir=resolve_companieshouse_cache_dir(environ=env),
            max_rps=max_rps,
            request_timeout_s=request_timeout_s,
            transport=transport,
            sleep_fn=sleep_fn,
            time_fn=time_fn,
        )

    def _headers(self) -> dict[str, str]:
        token = base64.b64encode(f"{self._api_key}:".encode("utf-8")).decode("ascii")
        return {
            "Accept": "application/json",
            "Authorization": f"Basic {token}",
        }

    def _cache_path_for_url(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self._cache_dir / f"{digest}.json"

    def _read_from_cache(self, *, url: str) -> dict[str, Any] | None:
        path = self._cache_path_for_url(url)
        if not path.exists():
            return None
        try:
            cached_payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(cached_payload, dict):
                return None
            return cast(dict[str, Any], cached_payload)
        except (OSError, json.JSONDecodeError):
            return None

    def _write_to_cache(self, *, url: str, payload: dict[str, Any]) -> None:
        path = self._cache_path_for_url(url)
        path.write_text(json.dumps(payload, separators=(",", ":"), sort_keys=True), encoding="utf-8")

    def _enforce_rate_limit(self) -> None:
        now_s = self._time_fn()
        if self._last_request_at_s is not None:
            elapsed_s = now_s - self._last_request_at_s
            wait_s = self._min_interval_s - elapsed_s
            if wait_s > 0:
                self._sleep_fn(wait_s)
                now_s = self._time_fn()
        self._last_request_at_s = now_s

    def _fetch_json(self, *, url: str) -> dict[str, Any]:
        cached = self._read_from_cache(url=url)
        if cached is not None:
            return cached

        self._enforce_rate_limit()
        try:
            response_text = self._transport(
                url=url,
                headers=self._headers(),
                timeout_s=self._request_timeout_s,
            )
            payload = json.loads(response_text)
        except HTTPError as exc:
            raise CompaniesHouseRequestError("Companies House HTTP request failed") from exc
        except (TimeoutError, URLError) as exc:
            raise CompaniesHouseRequestError("Companies House request failed") from exc
        except json.JSONDecodeError as exc:
            raise CompaniesHouseRequestError("Companies House response is not valid JSON") from exc

        if not isinstance(payload, dict):
            raise CompaniesHouseRequestError("Companies House response must be a JSON object")

        payload_dict = cast(dict[str, Any], payload)
        self._write_to_cache(url=url, payload=payload_dict)
        return payload_dict

    def search_companies(self, query: str) -> dict[str, Any]:
        normalized_query = query.strip()
        if not normalized_query:
            raise ValueError("query must not be empty")

        search_url = f"{self._base_url}/search/companies?{urlencode({'q': normalized_query})}"
        return self._fetch_json(url=search_url)

    def get_company_profile(self, company_number: str) -> dict[str, Any]:
        normalized_number = company_number.strip()
        if not normalized_number:
            raise ValueError("company_number must not be empty")

        profile_url = f"{self._base_url}/company/{quote(normalized_number)}"
        return self._fetch_json(url=profile_url)


_DEFAULT_CLIENT: CompaniesHouseClient | None = None


def _default_client() -> CompaniesHouseClient:
    global _DEFAULT_CLIENT
    if _DEFAULT_CLIENT is None:
        _DEFAULT_CLIENT = CompaniesHouseClient.from_env()
    return _DEFAULT_CLIENT


def search_companies(query: str) -> dict[str, Any]:
    return _default_client().search_companies(query)


def get_company_profile(company_number: str) -> dict[str, Any]:
    return _default_client().get_company_profile(company_number)
