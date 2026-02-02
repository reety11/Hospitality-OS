from __future__ import annotations

import json

from hospo_os.llm.gemini import InMemoryLlmClient, LlmResponse, LlmUsage
from hospo_os.storage import BigQueryAdapter, InMemoryBqClient
from hospo_os.virtual_controller.line_categorization import LINE_CATEGORY_PREDICTOR
from hospo_os.virtual_controller.line_categorization_llm import (
    LLM_LINE_CATEGORY_PREDICTOR,
    LineCategoryModelAdapter,
    ModelAssistedLineCategorizer,
)


def test_model_assisted_line_categorizer_calls_llm_and_logs_usage() -> None:
    payload = {
        "category_id": "utilities",
        "confidence": 0.91,
        "reasons": ["electricity bill"],
    }
    response = LlmResponse(
        output_text=json.dumps(payload),
        model="gemini-test",
        usage=LlmUsage(prompt_tokens=5, completion_tokens=7, total_tokens=12),
    )
    llm_client = InMemoryLlmClient([response])
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    adapter = LineCategoryModelAdapter(llm_client=llm_client, bq=bq)
    categorizer = ModelAssistedLineCategorizer(
        model_adapter=adapter,
        enable_model=True,
        model_min_confidence=0.7,
    )

    prediction = categorizer.predict_line(
        tenant_id="tenant-1",
        supplier_key="Unknown Supplier",
        line_description="Misc admin charge",
    )

    assert prediction.category_id == "utilities"
    assert prediction.predictor == LLM_LINE_CATEGORY_PREDICTOR
    assert llm_client.prompts

    run_queries = [record for record in bq_client.queries if "agent_runs" in record.sql]
    assert run_queries
    params = {param.name: param.value for param in run_queries[-1].parameters}
    token_usage = params["token_usage"]
    assert token_usage["total_tokens"] == 12
    assert token_usage["prompt_tokens"] == 5
    assert token_usage["completion_tokens"] == 7


def test_model_assisted_line_categorizer_skips_llm_when_confident() -> None:
    payload = {
        "category_id": "utilities",
        "confidence": 0.91,
        "reasons": ["electricity bill"],
    }
    response = LlmResponse(
        output_text=json.dumps(payload),
        model="gemini-test",
        usage=LlmUsage(prompt_tokens=5, completion_tokens=7, total_tokens=12),
    )
    llm_client = InMemoryLlmClient([response])
    bq_client = InMemoryBqClient()
    bq = BigQueryAdapter(bq_client)
    adapter = LineCategoryModelAdapter(llm_client=llm_client, bq=bq)
    categorizer = ModelAssistedLineCategorizer(
        model_adapter=adapter,
        enable_model=True,
        model_min_confidence=0.7,
    )

    prediction = categorizer.predict_line(
        tenant_id="tenant-1",
        supplier_key="Britvic Ltd",
        line_description="Coca Cola Zero 24x330ml",
    )

    assert prediction.predictor == LINE_CATEGORY_PREDICTOR
    assert not llm_client.prompts
    assert not [record for record in bq_client.queries if "agent_runs" in record.sql]
