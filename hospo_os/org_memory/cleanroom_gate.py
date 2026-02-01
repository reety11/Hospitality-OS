from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from typing import Any

from hospo_os.org_memory.chunking import OrgMemoryChunkRecord
from hospo_os.org_memory.embeddings import (
    InMemoryEmbeddingClient,
    InMemoryOrgMemoryEmbeddingRunStore,
    InMemoryOrgMemoryEmbeddingStore,
    InMemoryOrgMemoryEmbeddingUsageStore,
    OrgMemoryEmbeddingJobRunner,
)


def _fixture_chunk(*, chunk_id: str, doc_id: str, text: str, now: datetime) -> OrgMemoryChunkRecord:
    return OrgMemoryChunkRecord(
        tenant_id="tenant-1",
        chunk_id=chunk_id,
        doc_id=doc_id,
        doc_version=1,
        source_type="uploaded_doc",
        source_id=doc_id,
        site_id="site-1",
        occurred_at=now,
        chunk_index=0,
        char_start=0,
        char_end=len(text),
        text_excerpt=text,
        text_hash=f"hash-{chunk_id}",
        language=None,
        tags=None,
        site_scope=("site-1",),
        allowed_roles=("GM",),
        created_at=now,
    )


def run_org_memory_cleanroom_gate() -> dict[str, Any]:
    now = datetime(2026, 1, 30, tzinfo=timezone.utc)
    config: dict[str, object] = {
        "ingestion": {
            "embedding": {
                "provider": "test",
                "model": "test-embedding",
                "batch_size": 1,
                "vector_dim": 3,
                "max_qps": 100.0,
            }
        },
        "cost_controls": {
            "embeddings": {
                "max_embeddings_per_day": 1,
                "max_docs_per_day": 2,
                "hard_stop_on_cap": True,
            }
        },
    }

    chunks = [
        _fixture_chunk(chunk_id="fixture-1", doc_id="doc-fixture-a", text="Fixture A", now=now),
        _fixture_chunk(chunk_id="fixture-2", doc_id="doc-fixture-b", text="Fixture B", now=now),
    ]

    embedding_store = InMemoryOrgMemoryEmbeddingStore()
    usage_store = InMemoryOrgMemoryEmbeddingUsageStore()
    run_store = InMemoryOrgMemoryEmbeddingRunStore()
    runner = OrgMemoryEmbeddingJobRunner(
        embedding_client=InMemoryEmbeddingClient(),
        embedding_store=embedding_store,
        usage_store=usage_store,
        run_store=run_store,
    )
    result = runner.run(
        chunks=chunks,
        tenant_id="tenant-1",
        site_id="site-1",
        config=config,
        now=now,
    )

    usage = usage_store.get("tenant-1", now.date(), "site-1")
    run_logs = run_store.list_all()

    cap_limit = int(config["cost_controls"]["embeddings"]["max_embeddings_per_day"])
    caps_ok = (
        usage is not None
        and usage.embeddings_count <= cap_limit
        and usage.cap_stop_reason == "embeddings_per_day_cap"
        and usage.hard_stop_engaged
    )
    logs_ok = usage is not None and len(run_logs) > 0

    status = "passed" if caps_ok and logs_ok else "failed"
    return {
        "gate": "org_memory_cleanroom",
        "status": status,
        "generated_at": now.isoformat(),
        "checks": {
            "embedding_caps": {
                "status": "passed" if caps_ok else "failed",
                "details": {
                    "cap_limit": cap_limit,
                    "embeddings_count": 0 if usage is None else usage.embeddings_count,
                    "cap_stop_reason": None if usage is None else usage.cap_stop_reason,
                    "hard_stop_engaged": False if usage is None else usage.hard_stop_engaged,
                    "skipped_count": result.skipped_count,
                },
            },
            "embedding_logs": {
                "status": "passed" if logs_ok else "failed",
                "details": {
                    "usage_recorded": usage is not None,
                    "run_log_count": len(run_logs),
                },
            },
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run Org Memory cleanroom gate and emit a JSON report."
    )
    parser.add_argument(
        "--out",
        dest="out_path",
        help="Optional path to write the report JSON.",
    )
    args = parser.parse_args()

    report = run_org_memory_cleanroom_gate()
    payload = json.dumps(report, indent=2, sort_keys=True)
    print(payload)

    if args.out_path:
        with open(args.out_path, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.write("\n")

    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
