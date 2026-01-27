from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable

from jsonschema import Draft202012Validator


class LlmValidationError(RuntimeError):
    pass


@dataclass(frozen=True)
class ValidationResult:
    payload: dict[str, Any]
    attempts: int


def _parse_json(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        return json.loads(raw)
    raise LlmValidationError("Unsupported payload type")


def validate_with_repair(
    raw: Any,
    schema: dict[str, Any],
    max_attempts: int,
    repair_fn: Callable[[str, str], Any] | None = None,
) -> ValidationResult:
    """Validate LLM JSON output with bounded repair attempts.

    repair_fn receives (raw_text, error_message) and returns a new raw payload.
    """
    validator = Draft202012Validator(schema)
    attempts = 0
    current = raw

    while True:
        attempts += 1
        try:
            parsed = _parse_json(current)
        except Exception as exc:  # pragma: no cover - JSON parsing errors tested elsewhere
            if attempts > max_attempts or not repair_fn:
                raise LlmValidationError(f"Failed to parse JSON: {exc}") from exc
            current = repair_fn(str(current), f"parse_error: {exc}")
            continue

        errors = sorted(validator.iter_errors(parsed), key=lambda e: e.path)
        if not errors:
            return ValidationResult(payload=parsed, attempts=attempts)

        if attempts > max_attempts or not repair_fn:
            first = errors[0]
            path = ".".join([str(p) for p in first.path]) or "<root>"
            raise LlmValidationError(f"Schema validation error at {path}: {first.message}")

        error = errors[0]
        path = ".".join([str(p) for p in error.path]) or "<root>"
        current = repair_fn(json.dumps(parsed), f"schema_error at {path}: {error.message}")
