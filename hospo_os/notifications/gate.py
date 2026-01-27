from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time


@dataclass(frozen=True)
class QuietHours:
    enabled: bool
    start_local: time
    end_local: time
    bypass_severities: tuple[str, ...]


@dataclass(frozen=True)
class QueuePolicy:
    enabled: bool
    strategy: str
    digest_time_local: time


@dataclass(frozen=True)
class NotificationPolicy:
    quiet_hours: QuietHours
    queue_outside_quiet_hours: QueuePolicy


@dataclass(frozen=True)
class DeliveryLogEntry:
    tenant_id: str
    site_id: str | None
    recipient: str
    channel: str
    severity: str
    delivered_at: datetime
    message_id: str | None


class DeliveryLogStore:
    def __init__(self) -> None:
        self.entries: list[DeliveryLogEntry] = []

    def log(self, entry: DeliveryLogEntry) -> None:
        self.entries.append(entry)


def _within_quiet_hours(now_local: time, start: time, end: time) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= now_local < end
    return now_local >= start or now_local < end


class NotifierGate:
    def __init__(self, policy: NotificationPolicy) -> None:
        self.policy = policy

    def should_send(self, severity: str, now_local: time) -> bool:
        quiet = self.policy.quiet_hours
        if not quiet.enabled:
            return True
        if severity in quiet.bypass_severities:
            return True
        return not _within_quiet_hours(now_local, quiet.start_local, quiet.end_local)

    def queue_strategy(self) -> str:
        queue = self.policy.queue_outside_quiet_hours
        if not queue.enabled:
            return "send_immediately"
        return queue.strategy
