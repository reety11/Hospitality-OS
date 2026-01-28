from __future__ import annotations

from typing import Any

from hospo_os.util.deep_merge import deep_merge


def build_cadence_engine_site_overrides(
    prompt_pin_enabled: bool = True,
) -> dict[str, Any]:
    """Return default Cadence Engine site overrides for onboarding."""
    return {
        "config_version": "0.1",
        "shift_reports": {"prompt_pin_enabled": prompt_pin_enabled},
    }


def apply_cadence_engine_site_overrides(
    site_config: dict[str, Any],
    prompt_pin_enabled: bool = True,
) -> dict[str, Any]:
    """Apply default Cadence Engine overrides into a site config payload."""
    overrides = {
        "agents": {
            "cadence_engine": build_cadence_engine_site_overrides(prompt_pin_enabled),
        }
    }
    return deep_merge(site_config, overrides)
