from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Mapping
from urllib import request

DEFAULT_GEMINI_MODEL = "gemini-1.5-flash"
DEFAULT_GEMINI_API_ENV = "HOSPO_GEMINI_API_KEY"
DEFAULT_GEMINI_MODEL_ENV = "HOSPO_GEMINI_MODEL"


class LlmClientError(RuntimeError):
    pass


@dataclass(frozen=True)
class LlmUsage:
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None


@dataclass(frozen=True)
class LlmResponse:
    output_text: str
    model: str
    usage: LlmUsage
    raw_response: Mapping[str, Any] | None = None


class LlmClient:
    def generate(self, prompt: str, *, max_output_tokens: int) -> LlmResponse:
        raise NotImplementedError


@dataclass(frozen=True)
class GeminiSettings:
    api_key: str
    model: str = DEFAULT_GEMINI_MODEL
    temperature: float = 0.2

    @classmethod
    def from_env(cls) -> "GeminiSettings":
        api_key = os.environ.get(DEFAULT_GEMINI_API_ENV, "").strip()
        if not api_key:
            raise LlmClientError(f"Missing Gemini API key in {DEFAULT_GEMINI_API_ENV}")
        model = os.environ.get(DEFAULT_GEMINI_MODEL_ENV, DEFAULT_GEMINI_MODEL).strip()
        if not model:
            model = DEFAULT_GEMINI_MODEL
        return cls(api_key=api_key, model=model)


class GeminiClient(LlmClient):
    def __init__(self, settings: GeminiSettings) -> None:
        self._settings = settings

    def generate(self, prompt: str, *, max_output_tokens: int) -> LlmResponse:
        endpoint = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._settings.model}:generateContent?key={self._settings.api_key}"
        )
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "maxOutputTokens": max_output_tokens,
                "temperature": self._settings.temperature,
            },
        }
        data = json.dumps(payload).encode("utf-8")
        req = request.Request(
            endpoint,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=30) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # pragma: no cover - network failures
            raise LlmClientError(f"Gemini request failed: {exc}") from exc

        try:
            text = raw["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as exc:  # pragma: no cover - response shape varies
            raise LlmClientError("Gemini response missing text output") from exc

        usage_meta = raw.get("usageMetadata", {}) if isinstance(raw, dict) else {}
        usage = LlmUsage(
            prompt_tokens=_coerce_int(usage_meta.get("promptTokenCount")),
            completion_tokens=_coerce_int(usage_meta.get("candidatesTokenCount")),
            total_tokens=_coerce_int(usage_meta.get("totalTokenCount")),
        )
        return LlmResponse(
            output_text=text,
            model=self._settings.model,
            usage=usage,
            raw_response=raw,
        )


class InMemoryLlmClient(LlmClient):
    def __init__(self, responses: list[LlmResponse]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []

    def generate(self, prompt: str, *, max_output_tokens: int) -> LlmResponse:
        self.prompts.append(prompt)
        if not self._responses:
            raise LlmClientError("No queued responses for in-memory LLM client")
        return self._responses.pop(0)


def _coerce_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
