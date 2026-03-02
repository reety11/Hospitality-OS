from __future__ import annotations

import json
from pathlib import Path

import pytest

from hospo_os.cadence_engine.config import get_effective_cadence_config
from hospo_os.cadence_engine.shift_report_modules import resolve_shift_report_module_ids
from hospo_os.config.loader import ConfigValidationError
from hospo_os.onboarding.defaults import (
    apply_cadence_engine_site_overrides,
    build_cadence_engine_site_overrides,
)


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload))


def _cadence_engine_config(prompt_pin_enabled: bool = False) -> dict:
    return {
        "config_version": "0.3",
        "enabled": True,
        "shift_reports": {
            "enabled": True,
            "prompt_offset_mins": 45,
            "deadline_time_local": "02:00",
            "claim_hold_mins": 60,
            "prompt_pin_enabled": prompt_pin_enabled,
            "max_modules": 7,
            "template_mode": "single",
            "require_followups_module": True,
            "modules_library": [
                "service_overview",
                "guest_feedback",
                "vip_notes",
                "incidents",
                "ops_issues",
                "boh_quality",
                "stock_86",
                "labour_notes",
                "maintenance",
                "cash_variances",
                "followups_actions",
            ],
            "default_modules_selected": [
                "service_overview",
                "ops_issues",
                "boh_quality",
                "followups_actions",
            ],
            "reminders": {
                "enable_dm_nudges": True,
                "deadline_minus_mins_dm_to_gm": 60,
                "max_nudges_per_report": 3,
            },
            "voice": {
                "enabled": True,
                "stt_provider": "faster_whisper_cloudrun",
                "max_single_clip_seconds": 60,
                "per_report_audio_seconds_cap": 600,
                "daily_audio_seconds_cap": 1800,
                "stt_timeout_seconds": 60,
                "allow_rerecord": True,
                "max_rerecords_per_module": 1,
            },
        },
        "forecasting": {
            "enabled": True,
            "driver_mode": "covers_x_sph",
            "granularity": "day_service",
            "lookback_weeks": 8,
            "suggestion_use_booking_pace": True,
            "booking_pace": {
                "enabled": True,
                "snapshot_time_local": "06:00",
                "horizon_days": 14,
                "pace_lookback_weeks": 12,
                "min_history_weeks": 6,
                "fallback_mode": "baseline_only",
            },
            "approvals": {
                "require_approval": False,
                "approver_roles": ["Owner"],
            },
            "targets": {
                "labour_target_pct_of_sales": None,
                "cogs_target_pct_of_sales": None,
            },
        },
        "weekly_review": {
            "enabled": True,
            "schedule": {"day_of_week": "mon", "time_local": "09:00"},
            "reviewer_roles": ["Owner"],
            "approvals": {"require_approval": False, "approver_roles": ["Owner"]},
            "variance_thresholds": {
                "sales_pct": 0.05,
                "covers_pct": 0.05,
                "sph_pct": 0.05,
                "labour_pct_points": 5,
            },
        },
    }


def test_cadence_engine_config_merge_respects_site_overrides(tmp_path: Path, monkeypatch) -> None:
    tenant_config = {
        "config_version": "0.9",
        "tenant_id": "tenant-1",
        "agents": {"cadence_engine": _cadence_engine_config(prompt_pin_enabled=False)},
    }
    site_config = {
        "config_version": "0.9",
        "site_id": "site-1",
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "covers_source_priority": ["reservations"],
        "agents": {
            "cadence_engine": {
                "config_version": "0.1",
                "shift_reports": {
                    "prompt_pin_enabled": True,
                    "prompt_offset_mins": 30,
                },
            }
        },
    }

    tenant_path = tmp_path / "tenant_config.json"
    site_path = tmp_path / "site_config_site-1.json"
    _write_json(tenant_path, tenant_config)
    _write_json(site_path, site_config)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    effective = get_effective_cadence_config("tenant-1", "site-1")
    assert effective["shift_reports"]["prompt_pin_enabled"] is True
    assert effective["shift_reports"]["prompt_offset_mins"] == 30
    assert effective["shift_reports"]["max_modules"] == 7


def test_onboarding_sets_default_prompt_pin_override() -> None:
    overrides = build_cadence_engine_site_overrides()
    assert overrides["shift_reports"]["prompt_pin_enabled"] is True

    overrides_disabled = build_cadence_engine_site_overrides(prompt_pin_enabled=False)
    assert overrides_disabled["shift_reports"]["prompt_pin_enabled"] is False

    base = {"site_id": "site-1"}
    applied = apply_cadence_engine_site_overrides(base)
    assert applied["agents"]["cadence_engine"]["shift_reports"]["prompt_pin_enabled"] is True


def test_shift_report_modules_require_followups() -> None:
    config = {
        "shift_reports": {
            "max_modules": 7,
            "require_followups_module": True,
            "modules_library": [
                "service_overview",
                "followups_actions",
            ],
            "default_modules_selected": ["service_overview"],
        }
    }
    with pytest.raises(ConfigValidationError):
        resolve_shift_report_module_ids(config)
