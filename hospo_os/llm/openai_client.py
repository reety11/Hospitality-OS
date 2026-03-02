from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping

from openai import OpenAI

from hospo_os.llm.gemini import LlmClient, LlmClientError, LlmResponse, LlmUsage

DEFAULT_OPENAI_MODEL = "gpt-5-nano"
DEFAULT_OPENAI_API_ENV = "OPENAI_API_KEY"
DEFAULT_OPENAI_MODEL_ENV = "HOSPO_OPENAI_MODEL"
DEFAULT_OPENAI_TEMPERATURE = 0.2
DEFAULT_OPENAI_REASONING_EFFORT_ENV = "HOSPO_OPENAI_REASONING_EFFORT"


@dataclass(frozen=True)
class OpenAISettings:
    api_key: str
    model: str = DEFAULT_OPENAI_MODEL
    temperature: float = DEFAULT_OPENAI_TEMPERATURE
    reasoning_effort: str | None = None

    @classmethod
    def from_env(cls) -> "OpenAISettings":
        api_key = os.environ.get(DEFAULT_OPENAI_API_ENV, "").strip()
        if not api_key:
            raise LlmClientError(f"Missing OpenAI API key in {DEFAULT_OPENAI_API_ENV}")
        model = os.environ.get(DEFAULT_OPENAI_MODEL_ENV, DEFAULT_OPENAI_MODEL).strip()
        if not model:
            model = DEFAULT_OPENAI_MODEL
        reasoning_effort = os.environ.get(DEFAULT_OPENAI_REASONING_EFFORT_ENV, "").strip()
        return cls(
            api_key=api_key,
            model=model,
            reasoning_effort=reasoning_effort or None,
        )


class OpenAIClient(LlmClient):
    def __init__(self, settings: OpenAISettings) -> None:
        self._settings = settings
        self._client = OpenAI(api_key=settings.api_key)

    def generate(self, prompt: str, *, max_output_tokens: int) -> LlmResponse:
        params: dict[str, Any] = {
            "model": self._settings.model,
            "input": prompt,
            "max_output_tokens": max_output_tokens,
            "temperature": self._settings.temperature,
        }
        if self._settings.reasoning_effort:
            params["reasoning"] = {"effort": self._settings.reasoning_effort}
        try:
            response = self._client.responses.create(**params)
        except Exception as exc:  # pragma: no cover - network failures
            raise LlmClientError(f"OpenAI request failed: {exc}") from exc

        text = getattr(response, "output_text", None)
        if not text:
            try:
                text = response.output[0].content[0].text
            except Exception as exc:  # pragma: no cover - response shape varies
                raise LlmClientError("OpenAI response missing text output") from exc

        usage_meta = getattr(response, "usage", None)
        usage = _coerce_usage(usage_meta)
        return LlmResponse(
            output_text=text,
            model=self._settings.model,
            usage=usage,
            raw_response=_as_mapping(response),
        )


def _coerce_usage(usage_meta: Any) -> LlmUsage:
    if usage_meta is None:
        return LlmUsage(prompt_tokens=None, completion_tokens=None, total_tokens=None)
    if isinstance(usage_meta, Mapping):
        return LlmUsage(
            prompt_tokens=_coerce_int(usage_meta.get("input_tokens")),
            completion_tokens=_coerce_int(usage_meta.get("output_tokens")),
            total_tokens=_coerce_int(usage_meta.get("total_tokens")),
        )
    return LlmUsage(
        prompt_tokens=_coerce_int(getattr(usage_meta, "input_tokens", None)),
        completion_tokens=_coerce_int(getattr(usage_meta, "output_tokens", None)),
        total_tokens=_coerce_int(getattr(usage_meta, "total_tokens", None)),
    )


def _as_mapping(response: Any) -> Mapping[str, Any] | None:
    if isinstance(response, Mapping):
        return response
    dump = getattr(response, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    return None


def _coerce_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
