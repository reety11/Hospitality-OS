from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_GCP_PROJECT = "Hospo-OS"
DEFAULT_GCP_REGION = "europe-west2"
DEFAULT_GCP_PROJECT_ENV = "HOSPO_GCP_PROJECT"
DEFAULT_GCP_REGION_ENV = "HOSPO_GCP_REGION"


@dataclass(frozen=True)
class CoreSettings:
    gcp_project: str = DEFAULT_GCP_PROJECT
    gcp_region: str = DEFAULT_GCP_REGION

    @classmethod
    def from_env(cls) -> "CoreSettings":
        project = os.environ.get(DEFAULT_GCP_PROJECT_ENV, DEFAULT_GCP_PROJECT).strip()
        region = os.environ.get(DEFAULT_GCP_REGION_ENV, DEFAULT_GCP_REGION).strip()
        if not project:
            project = DEFAULT_GCP_PROJECT
        if not region:
            region = DEFAULT_GCP_REGION
        return cls(gcp_project=project, gcp_region=region)


__all__ = [
    "CoreSettings",
    "DEFAULT_GCP_PROJECT",
    "DEFAULT_GCP_PROJECT_ENV",
    "DEFAULT_GCP_REGION",
    "DEFAULT_GCP_REGION_ENV",
]
