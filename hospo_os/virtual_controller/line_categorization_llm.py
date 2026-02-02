from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from uuid import uuid4

from hospo_os.config.loader import resolve_schema
from hospo_os.llm.gemini import LlmClient, LlmClientError, LlmResponse
from hospo_os.llm.validator import LlmValidationError, validate_with_repair
from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES
from hospo_os.virtual_controller.line_categorization import (
    OVERHEAD_TAXONOMY,
    LineCategoryPrediction,
    OverrideAwareLineCategorizer,
)

LLM_LINE_CATEGORY_PREDICTOR = "vertex_gemini"
LLM_LINE_CATEGORY_PREDICTOR_VERSION = "v1"
DEFAULT_MODEL_MIN_CONFIDENCE = 0.7
DEFAULT_MAX_OUTPUT_TOKENS = 240
DEFAULT_MAX_JSON_REPAIR_ATTEMPTS = 2
MAX_REASON_ITEMS = 5

SCHEMA_PATH = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "schemas"
    / "virtual_controller_line_categorization.schema.json"
)

_CATEGORY_IDS = {category.category_id for category in OVERHEAD_TAXONOMY}


@dataclass(frozen=True)
class LineCategorizationTelemetry:
    model: str | None
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    calls: int
    validation_attempts: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "calls": self.calls,
            "validation_attempts": self.validation_attempts,
        }


@dataclass(frozen=True)
class LineCategoryModelAdapter:
    llm_client: LlmClient
    bq: BigQueryAdapter | None = None
    schema: dict[str, Any] | None = None
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    max_json_repair_attempts: int = DEFAULT_MAX_JSON_REPAIR_ATTEMPTS
    agent_id: str = "virtual_controller"
    run_type: str = "llm_line_categorization"

    def categorize(
        self,
        *,
        tenant_id: str | None,
        site_id: str | None,
        line_description: str | None,
        supplier_key: str | None,
        line_total_gbp: float | None = None,
        invoice_total_gbp: float | None = None,
        document_type: str | None = None,
        baseline: LineCategoryPrediction | None = None,
        line_id: str | None = None,
        now: datetime | None = None,
    ) -> LineCategoryPrediction | None:
        if not line_description or not line_description.strip():
            return None

        schema = self.schema or load_line_categorization_schema()
        responses: list[LlmResponse] = []
        started_at = now or datetime.now(timezone.utc)
        timer = time.monotonic()

        def call_llm(prompt_text: str) -> str:
            response = self.llm_client.generate(
                prompt_text,
                max_output_tokens=self.max_output_tokens,
            )
            responses.append(response)
            return response.output_text

        prompt = _build_llm_prompt(
            line_description=line_description,
            supplier_key=supplier_key,
            line_total_gbp=line_total_gbp,
            invoice_total_gbp=invoice_total_gbp,
            document_type=document_type,
            baseline=baseline,
        )

        def repair_fn(raw: str, error: str) -> str:
            repair_prompt = _build_llm_repair_prompt(raw, error)
            return call_llm(repair_prompt)

        status = "success"
        error_summary: str | None = None
        validation_attempts = 0

        try:
            output = call_llm(prompt)
            validation = validate_with_repair(
                output,
                schema,
                self.max_json_repair_attempts,
                repair_fn=repair_fn,
            )
            validation_attempts = validation.attempts
        except (LlmClientError, LlmValidationError, json.JSONDecodeError) as exc:
            status = "error"
            error_summary = str(exc)
            validation_attempts = max(1, len(responses))
            telemetry = _summarize_responses(responses, validation_attempts)
            self._log_usage(
                tenant_id=tenant_id,
                site_id=site_id,
                line_id=line_id,
                status=status,
                error_summary=error_summary,
                telemetry=telemetry,
                started_at=started_at,
                duration_ms=_elapsed_ms(timer),
                output_category_id=None,
            )
            return None

        telemetry = _summarize_responses(responses, validation_attempts)
        prediction = _prediction_from_payload(validation.payload)
        if prediction is None:
            status = "invalid_output"
            error_summary = "LLM output missing valid category_id"
        self._log_usage(
            tenant_id=tenant_id,
            site_id=site_id,
            line_id=line_id,
            status=status,
            error_summary=error_summary,
            telemetry=telemetry,
            started_at=started_at,
            duration_ms=_elapsed_ms(timer),
            output_category_id=prediction.category_id if prediction else None,
        )
        return prediction

    def _log_usage(
        self,
        *,
        tenant_id: str | None,
        site_id: str | None,
        line_id: str | None,
        status: str,
        error_summary: str | None,
        telemetry: LineCategorizationTelemetry,
        started_at: datetime,
        duration_ms: int,
        output_category_id: str | None,
    ) -> None:
        if not self.bq or not tenant_id:
            return
        dataset = self.bq.dataset_for_tenant(tenant_id)
        table = VIRTUAL_CONTROLLER_TABLES["agent_runs"]
        run_id = f"run_{uuid4().hex}"
        row = {
            "tenant_id": tenant_id,
            "run_id": run_id,
            "agent_id": self.agent_id,
            "run_type": self.run_type,
            "started_at": started_at,
            "ended_at": started_at,
            "status": status,
            "input_ref": f"line:{line_id}" if line_id else None,
            "output_ref": output_category_id,
            "token_usage": telemetry.as_dict(),
            "error_summary": error_summary,
            "duration_ms": duration_ms,
        }
        self.bq.upsert(table, dataset, row)


class ModelAssistedLineCategorizer:
    def __init__(
        self,
        *,
        base: OverrideAwareLineCategorizer | None = None,
        model_adapter: LineCategoryModelAdapter | None = None,
        enable_model: bool = False,
        model_min_confidence: float = DEFAULT_MODEL_MIN_CONFIDENCE,
    ) -> None:
        self._base = base or OverrideAwareLineCategorizer()
        self._model_adapter = model_adapter
        self._enable_model = enable_model
        self._model_min_confidence = model_min_confidence

    def predict_line(
        self,
        *,
        tenant_id: str | None = None,
        site_id: str | None = None,
        supplier_key: str | None,
        line_description: str | None,
        line_total_gbp: float | None = None,
        invoice_total_gbp: float | None = None,
        document_type: str | None = None,
        line_id: str | None = None,
        baseline: LineCategoryPrediction | None = None,
        now: datetime | None = None,
    ) -> LineCategoryPrediction:
        base_prediction = baseline or self._base.predict_line(
            tenant_id=tenant_id,
            supplier_key=supplier_key,
            line_description=line_description,
        )
        if not self._enable_model or self._model_adapter is None:
            return base_prediction
        if base_prediction.confidence >= self._model_min_confidence:
            return base_prediction
        model_prediction = self._model_adapter.categorize(
            tenant_id=tenant_id,
            site_id=site_id,
            line_description=line_description,
            supplier_key=supplier_key,
            line_total_gbp=line_total_gbp,
            invoice_total_gbp=invoice_total_gbp,
            document_type=document_type,
            baseline=base_prediction,
            line_id=line_id,
            now=now,
        )
        if model_prediction is None:
            return base_prediction
        if model_prediction.confidence < base_prediction.confidence:
            return base_prediction
        return model_prediction


def load_line_categorization_schema() -> dict[str, Any]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    return resolve_schema(schema, SCHEMA_PATH.parent)


def _build_llm_prompt(
    *,
    line_description: str,
    supplier_key: str | None,
    line_total_gbp: float | None,
    invoice_total_gbp: float | None,
    document_type: str | None,
    baseline: LineCategoryPrediction | None,
) -> str:
    context_lines: list[str] = []
    if supplier_key:
        context_lines.append(f"Supplier: {supplier_key}")
    if document_type:
        context_lines.append(f"Document type: {document_type}")
    if line_total_gbp is not None:
        context_lines.append(f"Line total GBP: {line_total_gbp:.2f}")
    if invoice_total_gbp is not None:
        context_lines.append(f"Invoice total GBP: {invoice_total_gbp:.2f}")
    if baseline is not None:
        context_lines.append(
            "Baseline suggestion: " f"{baseline.category_id} (confidence {baseline.confidence:.2f})"
        )
    context_text = "\n".join(context_lines)
    categories_text = _format_categories(OVERHEAD_TAXONOMY)
    return (
        "You are categorising invoice line items into overhead categories. "
        "Return JSON only with fields: category_id, confidence, reasons.\n"
        "Choose category_id from the list below. If unsure, use category_id=other "
        "with low confidence.\n\n"
        f"Categories:\n{categories_text}\n\n"
        f"{context_text}\n"
        f"Line description: {line_description}"
    )


def _build_llm_repair_prompt(raw: str, error: str) -> str:
    return (
        "Fix the JSON to match the line categorisation schema. "
        "Return JSON only with category_id, confidence, reasons.\n"
        f"Error: {error}\n\n"
        f"Raw JSON:\n{raw}"
    )


def _prediction_from_payload(payload: dict[str, Any]) -> LineCategoryPrediction | None:
    category_id = _normalize_category_id(payload.get("category_id"))
    if not category_id:
        return None
    confidence = _coerce_confidence(payload.get("confidence"))
    reasons = _coerce_reasons(payload.get("reasons"))
    if not reasons:
        reasons = ("llm_reason:unspecified",)
    return LineCategoryPrediction(
        category_id=category_id,
        confidence=confidence,
        reason_codes=reasons,
        predictor=LLM_LINE_CATEGORY_PREDICTOR,
        predictor_version=LLM_LINE_CATEGORY_PREDICTOR_VERSION,
    )


def _normalize_category_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text or text not in _CATEGORY_IDS:
        return None
    return text


def _coerce_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, confidence))


def _coerce_reasons(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, Iterable):
        items = [str(item) for item in value]
    else:
        return ()
    cleaned = []
    for item in items:
        text = str(item).strip()
        if text:
            cleaned.append(text)
        if len(cleaned) >= MAX_REASON_ITEMS:
            break
    return tuple(cleaned)


def _format_categories(categories: Iterable[Any]) -> str:
    lines = []
    for category in categories:
        lines.append(f"- {category.category_id}: {category.label} ({category.description})")
    return "\n".join(lines)


def _summarize_responses(
    responses: list[LlmResponse],
    validation_attempts: int,
) -> LineCategorizationTelemetry:
    prompt_tokens = _sum_tokens([resp.usage.prompt_tokens for resp in responses])
    completion_tokens = _sum_tokens([resp.usage.completion_tokens for resp in responses])
    total_tokens = _sum_tokens([resp.usage.total_tokens for resp in responses])
    model = responses[-1].model if responses else None
    return LineCategorizationTelemetry(
        model=model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        calls=len(responses),
        validation_attempts=validation_attempts,
    )


def _sum_tokens(values: list[int | None]) -> int:
    return sum(value for value in values if isinstance(value, int))


def _elapsed_ms(start: float) -> int:
    return int((time.monotonic() - start) * 1000)


__all__ = [
    "DEFAULT_MODEL_MIN_CONFIDENCE",
    "LLM_LINE_CATEGORY_PREDICTOR",
    "LLM_LINE_CATEGORY_PREDICTOR_VERSION",
    "LineCategoryModelAdapter",
    "LineCategorizationTelemetry",
    "ModelAssistedLineCategorizer",
    "load_line_categorization_schema",
]
