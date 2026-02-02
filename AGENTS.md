# AGENTS

## Testing
- python3 -m pytest hospo_os/tests/test_cadence_engine_shift_report_flow.py
- ./scripts/validate.sh (ruff + full pytest)
- ./scripts/validate_infra.sh (terraform fmt/validate; skips when terraform missing)
