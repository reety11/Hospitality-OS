from __future__ import annotations

from hospo_os.org_memory.cleanroom_gate import run_org_memory_cleanroom_gate


def test_org_memory_cleanroom_gate_report() -> None:
    report = run_org_memory_cleanroom_gate()
    assert report["status"] == "passed"
    checks = report["checks"]
    assert checks["embedding_caps"]["status"] == "passed"
    assert checks["embedding_logs"]["status"] == "passed"
