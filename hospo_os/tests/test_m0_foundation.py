from __future__ import annotations

import json
from datetime import time
from pathlib import Path

import pytest

from hospo_os.action_hub.config import get_effective_action_hub_policy
from hospo_os.auth.identity import IdentityStore, InviteError, UnboundUserError
from hospo_os.auth.rbac import RBACError, UserContext, assert_role_allowed
from hospo_os.config.loader import ConfigValidationError, load_config_files
from hospo_os.idempotency.store import (
    IdempotencyError,
    IdempotencyStore,
    build_email_provider_key,
    build_telegram_callback_key,
    build_telegram_update_key,
)
from hospo_os.llm.validator import LlmValidationError, validate_with_repair
from hospo_os.notifications.gate import (
    NotificationPolicy,
    NotifierGate,
    QueuePolicy,
    QuietHours,
)
from hospo_os.storage.gcs import InMemoryGcsClient
from hospo_os.telegram.media import store_telegram_media
from hospo_os.telegram.message_builder import MAX_TELEGRAM_MESSAGE_LEN, TelegramMessageBuilder
from hospo_os.util.deep_merge import deep_merge


def _write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload))


def _action_hub_config() -> dict:
    return {
        "config_version": "0.2",
        "enabled": True,
        "acknowledgement": {
            "enabled": True,
            "ack_window_hours": 24,
            "due_soon_window_days": 7,
            "ack_is_implicit_on_any_update": True,
            "send_ack_notifications": False,
        },
        "attachments": {
            "enabled": True,
            "max_attachments_per_task": 5,
            "max_total_bytes_per_task": 1_000_000,
            "allowed_mime_types": ["image/png"],
        },
        "capture": {
            "email": {
                "enabled": False,
                "forwarding_address": None,
                "mode": "first_line_comment",
                "default_confirm_role": "Owner",
                "require_confirmation": True,
            },
            "meeting_notes": {
                "enabled": False,
                "ingestion_mode": "off",
            },
            "shift_reports": {
                "enabled": True,
                "mode": "candidates_only",
                "max_candidates_per_shift_report": 5,
                "safety_bypass_enabled": True,
                "overflow_candidate_enabled": True,
                "overflow_bucket_id": "ops_overflow",
                "max_followups_chars_per_item": 400,
            },
            "telegram": {
                "enabled": True,
                "mode": "tag_and_command",
                "allow_pinning": False,
                "group_ack": {"enabled": True, "template": "ok"},
                "dm_confirmation": {
                    "required": True,
                    "draft_expiry_days": 7,
                    "max_open_drafts_per_user": 10,
                },
                "task_list": {"page_size": 5, "max_pages": 10},
            },
            "whatsapp": {
                "enabled": True,
                "explicit_prefixes": ["task:"],
                "explicit_default_severity": "P2",
                "ambient_capture": {
                    "enabled": True,
                    "mode": "candidates_only",
                    "min_message_chars": 12,
                    "trigger_phrases": ["please"],
                    "max_candidates_per_day_per_site": 40,
                },
            },
        },
        "continuous_improvement": {
            "enabled": True,
            "closure_prompt_enabled": True,
            "followup_creation_mode": "candidate",
            "followup_required_bucket_ids": ["cleanliness"],
            "repeat_detection": {
                "enabled": True,
                "lookback_days": 90,
                "repeat_threshold_count": 3,
                "min_shared_keywords": 1,
            },
        },
        "deadlines": {"default_due_hours_by_severity": {"P0": 2, "P1": 24, "P2": 72, "P3": 168}},
        "escalation": {
            "enabled": True,
            "role_escalation_chain": {"GM": ["Owner"]},
            "overdue_grace_hours_by_severity": {"P0": 0, "P1": 24, "P2": 72, "P3": 168},
            "blocked_stale_days": 7,
        },
        "llm": {
            "digest_summarisation": {
                "enabled": False,
                "max_output_tokens": 500,
                "max_tasks_in_context": 10,
            },
            "task_breakdown": {"enabled": False, "max_output_tokens": 600},
            "task_extraction": {
                "enabled": True,
                "max_output_tokens": 600,
                "max_calls_per_day_per_tenant": 200,
                "require_human_confirmation": True,
                "auto_promote": {"enabled": False, "min_model_confidence": 0.9},
            },
        },
        "prioritisation": {"max_prioritised_open_tasks_per_site": 20},
        "reminders": {
            "weekly_digest": {
                "enabled": True,
                "day_of_week": "mon",
                "time_local": "09:00",
                "max_tasks_in_message": 20,
                "include_due_within_days": 7,
            },
            "due_soon_nudges": {
                "enabled": True,
                "send_when_due_within_hours": 72,
                "min_gap_hours_between_nudges_per_task": 72,
            },
            "candidate_triage": {
                "enabled": True,
                "notify_role": "GM",
                "day_of_week": "mon",
                "time_local": "08:45",
            },
        },
        "routing": {
            "default_assigned_role": "GM",
            "triage_owner_role": "GM",
            "bucket_rules": [
                {
                    "assigned_role": "GM",
                    "bucket_id": "cleanliness",
                    "default_due_days": 2,
                    "default_severity": "P2",
                    "display_name": "Cleanliness",
                    "keywords": ["clean"],
                }
            ],
        },
    }


def test_deep_merge_overrides_arrays() -> None:
    base = {"arr": [1, 2], "obj": {"a": 1}}
    override = {"arr": [3], "obj": {"b": 2}}
    merged = deep_merge(base, override)
    assert merged["arr"] == [3]
    assert merged["obj"] == {"a": 1, "b": 2}


def test_config_loader_validates_and_merges(tmp_path: Path) -> None:
    tenant_config = {
        "config_version": "0.9",
        "tenant_id": "tenant-1",
        "agents": {"action_hub": _action_hub_config()},
        "notification_policy": {
            "default_channel": "telegram_dm",
            "queue_outside_quiet_hours": {
                "enabled": True,
                "strategy": "send_at_digest_time",
                "digest_time_local": "07:15",
            },
            "quiet_hours": {
                "enabled": True,
                "start_local": "23:00",
                "end_local": "07:00",
                "bypass_severities": ["P0"],
            },
        },
    }
    site_config = {
        "config_version": "0.9",
        "site_id": "site-1",
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "covers_source_priority": ["reservations"],
        "agents": {
            "action_hub": {
                "attachments": {"allowed_mime_types": ["application/pdf"]},
                "capture": {"telegram": {"task_list": {"page_size": 3}}},
                "routing": {"triage_owner_role": "Owner"},
            }
        },
        "notification_policy": {
            "default_channel": "telegram_dm",
            "queue_outside_quiet_hours": {
                "enabled": True,
                "strategy": "send_at_end_of_quiet_hours",
                "digest_time_local": "07:30",
            },
            "quiet_hours": {
                "enabled": True,
                "start_local": "22:00",
                "end_local": "06:00",
                "bypass_severities": ["P0"],
            },
        },
    }

    tenant_path = tmp_path / "tenant.json"
    site_path = tmp_path / "site.json"
    _write_json(tenant_path, tenant_config)
    _write_json(site_path, site_config)

    schema_dir = Path(__file__).resolve().parents[2] / "docs" / "schemas"
    tenant_schema = schema_dir / "tenant_config.schema.latest.json"
    site_schema = schema_dir / "site_config.schema.latest.json"

    loaded = load_config_files(tenant_path, site_path, tenant_schema, site_schema)
    assert loaded.tenant["tenant_id"] == "tenant-1"
    assert loaded.effective["site_id"] == "site-1"
    assert loaded.effective["notification_policy"]["quiet_hours"]["start_local"] == "22:00"
    assert loaded.effective["agents"]["action_hub"]["attachments"]["allowed_mime_types"] == [
        "application/pdf"
    ]
    assert loaded.effective["agents"]["action_hub"]["routing"]["default_assigned_role"] == "GM"
    assert loaded.effective["agents"]["action_hub"]["routing"]["triage_owner_role"] == "Owner"
    assert loaded.effective["agents"]["action_hub"]["capture"]["telegram"]["task_list"] == {
        "page_size": 3,
        "max_pages": 10,
    }


def test_config_loader_rejects_invalid(tmp_path: Path) -> None:
    tenant_path = tmp_path / "tenant.json"
    site_path = tmp_path / "site.json"
    _write_json(tenant_path, {"tenant_id": "missing", "agents": {}})
    _write_json(site_path, {"site_id": "site-1"})

    schema_dir = Path(__file__).resolve().parents[2] / "docs" / "schemas"
    tenant_schema = schema_dir / "tenant_config.schema.latest.json"
    site_schema = schema_dir / "site_config.schema.latest.json"

    with pytest.raises(ConfigValidationError):
        load_config_files(tenant_path, site_path, tenant_schema, site_schema)


def test_action_hub_effective_policy_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tenant_config = {
        "config_version": "0.9",
        "tenant_id": "tenant-1",
        "agents": {"action_hub": _action_hub_config()},
    }
    site_config = {
        "config_version": "0.9",
        "site_id": "site-1",
        "service_windows": [{"days": ["mon"], "start": "09:00", "end": "17:00"}],
        "covers_source_priority": ["reservations"],
        "agents": {
            "action_hub": {
                "attachments": {"allowed_mime_types": ["application/pdf"]},
                "capture": {"telegram": {"task_list": {"page_size": 3}}},
                "routing": {"triage_owner_role": "Owner"},
            }
        },
    }

    tenant_path = tmp_path / "tenant_config.json"
    site_path = tmp_path / "site_config_site-1.json"
    _write_json(tenant_path, tenant_config)
    _write_json(site_path, site_config)
    monkeypatch.setenv("HOSPO_CONFIG_DIR", str(tmp_path))

    policy = get_effective_action_hub_policy("tenant-1", "site-1")
    assert policy["attachments"]["allowed_mime_types"] == ["application/pdf"]
    assert policy["routing"]["default_assigned_role"] == "GM"
    assert policy["routing"]["triage_owner_role"] == "Owner"
    assert policy["capture"]["telegram"]["task_list"] == {"page_size": 3, "max_pages": 10}


def test_identity_invite_and_binding() -> None:
    store = IdentityStore()
    store.issue_invite("token-1", "tenant-1", ["gm"], ["site-1"], "admin")
    binding = store.claim_invite("token-1", "tg-1", "hospo-1")
    assert binding.telegram_user_id == "tg-1"

    found = store.require_binding("tenant-1", "tg-1")
    assert found.hospo_user_id == "hospo-1"

    store.deactivate_user("tenant-1", "tg-1")
    with pytest.raises(UnboundUserError):
        store.require_binding("tenant-1", "tg-1")


def test_identity_invite_upsert_is_idempotent() -> None:
    store = IdentityStore()
    first = store.issue_invite("token-1", "tenant-1", ["gm"], ["site-1"], "admin")
    second = store.issue_invite("token-1", "tenant-1", ["gm"], ["site-1"], "admin")
    assert first == second


def test_identity_claim_invite_is_idempotent() -> None:
    store = IdentityStore()
    store.issue_invite("token-1", "tenant-1", ["gm"], ["site-1"], "admin")
    first = store.claim_invite("token-1", "tg-1", "hospo-1")
    second = store.claim_invite("token-1", "tg-1", "hospo-1")
    assert first == second


def test_identity_rejects_reuse() -> None:
    store = IdentityStore()
    store.issue_invite("token-1", "tenant-1", ["gm"], ["site-1"], "admin")
    store.claim_invite("token-1", "tg-1", "hospo-1")
    with pytest.raises(InviteError):
        store.claim_invite("token-1", "tg-2", "hospo-2")


def test_rbac_permission_enforced() -> None:
    user = UserContext(tenant_id="tenant-1", user_id="u1", roles=("staff",), site_ids=("site-1",))
    with pytest.raises(RBACError):
        assert_role_allowed("bind_chat", user)

    manager = UserContext(
        tenant_id="tenant-1",
        user_id="u2",
        roles=("gm",),
        site_ids=("site-1",),
    )
    assert_role_allowed("bind_chat", manager)


def test_idempotency_store() -> None:
    store = IdempotencyStore()
    key = build_telegram_update_key("tenant", "123")
    assert store.check_and_record(key) is True
    assert store.check_and_record(key) is False
    with pytest.raises(IdempotencyError):
        store.require_new(key)

    callback_key = build_telegram_callback_key("tenant", "cb-1")
    assert store.check_and_record(callback_key) is True

    email_key = build_email_provider_key("tenant", "sendgrid", "msg-1")
    assert store.check_and_record(email_key) is True


def test_message_builder_chunks_and_paginates() -> None:
    builder = TelegramMessageBuilder(max_len=50)
    text = "A" * 120
    chunks = builder.chunk_text(text)
    assert all(len(chunk) <= 50 for chunk in chunks)

    full_builder = TelegramMessageBuilder()
    items = [f"item-{i}" for i in range(7)]
    msg = full_builder.build_list("Title", items, page=2, page_size=3)
    assert "Page 2/3" in msg.text
    assert len(msg.text) <= MAX_TELEGRAM_MESSAGE_LEN


def test_llm_validator_repair_loop() -> None:
    schema = {"type": "object", "properties": {"foo": {"type": "string"}}, "required": ["foo"]}
    raw = '{"bar": 1}'

    def repair_fn(raw_text: str, error: str) -> str:
        return '{"foo": "ok"}'

    result = validate_with_repair(raw, schema, max_attempts=2, repair_fn=repair_fn)
    assert result.payload["foo"] == "ok"

    with pytest.raises(LlmValidationError):
        validate_with_repair(raw, schema, max_attempts=0, repair_fn=repair_fn)


def test_notifier_gate_quiet_hours() -> None:
    policy = NotificationPolicy(
        quiet_hours=QuietHours(
            enabled=True,
            start_local=time(23, 0),
            end_local=time(7, 0),
            bypass_severities=("P0",),
        ),
        queue_outside_quiet_hours=QueuePolicy(
            enabled=True,
            strategy="send_at_digest_time",
            digest_time_local=time(7, 15),
        ),
    )
    gate = NotifierGate(policy)
    assert gate.should_send("P0", time(1, 0)) is True
    assert gate.should_send("P2", time(1, 0)) is False
    assert gate.should_send("P2", time(9, 0)) is True


def test_telegram_media_storage() -> None:
    gcs = InMemoryGcsClient()
    stored = store_telegram_media(
        gcs=gcs,
        bucket="bucket",
        tenant_id="tenant",
        site_id="site",
        update_id="update-1",
        file_id="file-1",
        data=b"hello",
        content_type="text/plain",
        signed_url_ttl_seconds=60,
    )
    assert stored.gs_uri.startswith("gs://bucket/")
    assert stored.signed_url.startswith("https://signed.example/")
    assert stored.size_bytes == 5
