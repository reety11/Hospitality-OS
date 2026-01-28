from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping


@dataclass(frozen=True)
class AgentRunEntry:
    tenant_id: str
    run_id: str
    agent_id: str
    run_type: str
    started_at: datetime
    ended_at: datetime
    status: str
    input_ref: str | None
    output_ref: str | None
    token_usage: Mapping[str, Any]
    error_summary: str | None
    metadata: Mapping[str, Any] | None = None


class AgentRunStore:
    def record(self, entry: AgentRunEntry) -> None:
        raise NotImplementedError

    def list_all(self) -> list[AgentRunEntry]:
        raise NotImplementedError


class InMemoryAgentRunStore(AgentRunStore):
    def __init__(self) -> None:
        self._entries: list[AgentRunEntry] = []

    def record(self, entry: AgentRunEntry) -> None:
        self._entries.append(entry)

    def list_all(self) -> list[AgentRunEntry]:
        return list(self._entries)
