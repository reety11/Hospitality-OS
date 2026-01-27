from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List


@dataclass
class BundledMessage:
    bundle_key: str
    messages: list[str]


class NotificationBundler:
    """Collect messages by bundle key for a single run."""

    def __init__(self) -> None:
        self._bundles: Dict[str, List[str]] = {}

    def add(self, bundle_key: str, message: str) -> None:
        self._bundles.setdefault(bundle_key, []).append(message)

    def flush(self) -> list[BundledMessage]:
        bundles = [BundledMessage(key, msgs) for key, msgs in self._bundles.items()]
        self._bundles = {}
        return bundles
