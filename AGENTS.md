# AGENTS

## Testing
- python3 -m pytest hospo_os/tests/test_cadence_engine_shift_report_flow.py
- ./scripts/validate.sh (ruff + full pytest)
- ./scripts/validate_infra.sh (terraform fmt/validate; skips when terraform missing)

## Runtime
- HOSPO_CONFIG_DIR must point to the directory containing tenant_config.json and site_config_*.json (validated on startup).
