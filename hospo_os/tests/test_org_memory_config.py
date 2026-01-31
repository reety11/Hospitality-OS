from __future__ import annotations

import json
from pathlib import Path

import pytest

from hospo_os.config.loader import ConfigValidationError
from hospo_os.org_memory.config import get_effective_org_memory_config


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload))


def _org_memory_config(*, enabled: bool = True, max_answer_chars: int = 2200) -> dict:
    return {
        "config_version": "0.1",
        "enabled": enabled,
        "sources": {
            "uploaded_docs": True,
            "shift_reports": True,
            "weekly_reviews": True,
            "tasks": True,
            "forecasts": False,
            "finance_docs": False,
        },
        "ingestion": {
            "allow_uploads": True,
            "allowed_mime_types": ["application/pdf"],
            "max_file_size_mb": 25,
            "chunking": {
                "chunk_size_chars": 1800,
                "chunk_overlap_chars": 200,
                "max_chunks_per_doc": 800,
            },
            "embedding": {
                "provider": "vertex_ai",
                "model": "text-embedding-004",
                "batch_size": 32,
                "vector_dim": 768,
            },
        },
        "retrieval": {
            "vector_store": "bigquery_vector",
            "top_k": 8,
            "min_similarity": 0.2,
            "max_sources": 6,
            "recency_boost_days": 30,
        },
        "answer_generation": {
            "enabled": True,
            "llm_enabled": True,
            "require_citations": True,
            "deny_without_citations": True,
            "max_answer_chars": max_answer_chars,
        },
        "handoffs": {
            "action_hub": {
                "allow_create_task_from_answer": True,
                "require_dm_confirm": True,
                "default_due_date_days": 2,
            },
            "knowledge_gap": {
                "allow_create_candidate": True,
                "default_owner_role": "GM",
                "default_due_date_days": 7,
            },
        },
        "cost_controls": {
            "embeddings": {
                "max_embeddings_per_day": 20000,
                "max_docs_per_day": 200,
            },
            "llm_answers": {
                "max_answers_per_day": 500,
                "hard_stop_on_cap": True,
            },
        },
    }


def test_org_memory_config_merge_respects_site_overrides(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_config = {
        "config_version": "0.9",
        "tenant_id": "tenant-1",
        "agents": {"org_memory": _org_memory_config(enabled=True, max_answer_chars=2200)},
    }
    site_config = {
        "config_version": "0.9",
        "site_id": "site-1",
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "covers_source_priority": ["reservations"],
        "agents": {
            "org_memory": {
                "enabled": False,
                "retrieval": {"top_k": 4},
                "answer_generation": {"max_answer_chars": 1200},
                "ingestion": {"chunking": {"chunk_size_chars": 1500}},
            }
        },
    }

    tenant_path = tmp_path / "tenant_config.json"
    site_path = tmp_path / "site_config_site-1.json"
    _write_json(tenant_path, tenant_config)
    _write_json(site_path, site_config)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    merged = get_effective_org_memory_config("tenant-1", "site-1")
    assert merged["enabled"] is False
    assert merged["retrieval"]["top_k"] == 4
    assert merged["answer_generation"]["max_answer_chars"] == 1200
    assert merged["ingestion"]["chunking"]["chunk_size_chars"] == 1500
    assert merged["retrieval"]["max_sources"] == 6


def test_org_memory_config_requires_latest_schema(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_config = {
        "config_version": "0.9",
        "tenant_id": "tenant-1",
        "agents": {"org_memory": _org_memory_config()},
    }
    tenant_config["agents"]["org_memory"]["config_version"] = "0.0"
    site_config = {
        "config_version": "0.9",
        "site_id": "site-1",
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "covers_source_priority": ["reservations"],
    }

    tenant_path = tmp_path / "tenant_config.json"
    site_path = tmp_path / "site_config_site-1.json"
    _write_json(tenant_path, tenant_config)
    _write_json(site_path, site_config)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    with pytest.raises(ConfigValidationError):
        get_effective_org_memory_config("tenant-1", "site-1")
