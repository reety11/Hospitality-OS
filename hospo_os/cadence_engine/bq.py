from __future__ import annotations

from hospo_os.storage.bq import BqField, BqTable, create_table_ddl, merge_statement

CADENCE_ENGINE_TABLES: dict[str, BqTable] = {
    "cadence_booking_snapshots": BqTable(
        name="cadence_booking_snapshots",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("snapshot_date", "DATE"),
            BqField("service_date", "DATE"),
            BqField("service_name", "STRING"),
            BqField("booked_covers", "INT64"),
            BqField("booked_count", "INT64"),
            BqField("source", "STRING"),
            BqField("raw_gcs_uri", "STRING"),
        ),
        primary_key=("tenant_id", "site_id", "snapshot_date", "service_date", "service_name"),
        partition="snapshot_date",
        cluster=("site_id", "service_date", "service_name"),
    ),
    "cadence_forecast_versions": BqTable(
        name="cadence_forecast_versions",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("forecast_version_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("week_start_date", "DATE"),
            BqField("status", "STRING"),
            BqField("created_at", "TIMESTAMP"),
            BqField("created_by_user_id", "STRING"),
            BqField("submitted_at", "TIMESTAMP"),
            BqField("approved_at", "TIMESTAMP"),
            BqField("approved_by_user_id", "STRING"),
            BqField("driver_mode", "STRING"),
            BqField("payload_json", "JSON"),
            BqField("assumptions_text", "STRING"),
            BqField("evidence_bundle_json", "JSON"),
        ),
        primary_key=("tenant_id", "forecast_version_id"),
        partition="week_start_date",
        cluster=("site_id", "status"),
    ),
    "cadence_prompt_log": BqTable(
        name="cadence_prompt_log",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("prompt_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("prompt_type", "STRING"),
            BqField("channel", "STRING"),
            BqField("sent_at", "TIMESTAMP"),
            BqField("provider_message_id", "STRING"),
            BqField("related_record_id", "STRING"),
            BqField("payload_json", "JSON"),
        ),
        primary_key=("tenant_id", "prompt_id"),
        partition="DATE(sent_at)",
        cluster=("site_id", "prompt_type", "channel"),
    ),
    "cadence_shift_report_sections": BqTable(
        name="cadence_shift_report_sections",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("shift_report_id", "STRING"),
            BqField("section_id", "STRING"),
            BqField("section_type", "STRING"),
            BqField("status", "STRING"),
            BqField("claimed_by_user_id", "STRING"),
            BqField("started_at", "TIMESTAMP"),
            BqField("submitted_at", "TIMESTAMP"),
            BqField("module_answers_json", "JSON"),
            BqField("followups_text", "STRING"),
            BqField("audio_refs_json", "JSON"),
        ),
        primary_key=("tenant_id", "shift_report_id", "section_id"),
        cluster=("shift_report_id", "section_type", "status"),
    ),
    "cadence_shift_reports": BqTable(
        name="cadence_shift_reports",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("shift_report_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("service_date", "DATE"),
            BqField("service_name", "STRING"),
            BqField("status", "STRING"),
            BqField("created_at", "TIMESTAMP"),
            BqField("created_by_user_id", "STRING"),
            BqField("submitted_at", "TIMESTAMP"),
            BqField("covers_actual", "INT64"),
            BqField("sales_actual_gbp", "NUMERIC"),
            BqField("bookings_snapshot_json", "JSON"),
            BqField("weather_snapshot_json", "JSON"),
            BqField("template_id", "STRING"),
            BqField("module_answers_json", "JSON"),
            BqField("followups_text", "STRING"),
            BqField("evidence_bundle_json", "JSON"),
        ),
        primary_key=("tenant_id", "shift_report_id"),
        partition="service_date",
        cluster=("site_id", "service_name", "status"),
    ),
    "cadence_weekly_review_versions": BqTable(
        name="cadence_weekly_review_versions",
        fields=(
            BqField("tenant_id", "STRING"),
            BqField("weekly_review_version_id", "STRING"),
            BqField("site_id", "STRING"),
            BqField("week_start_date", "DATE"),
            BqField("status", "STRING"),
            BqField("created_at", "TIMESTAMP"),
            BqField("created_by_user_id", "STRING"),
            BqField("submitted_at", "TIMESTAMP"),
            BqField("snapshot_json", "JSON"),
            BqField("commentary_json", "JSON"),
            BqField("followups_text", "STRING"),
            BqField("evidence_bundle_json", "JSON"),
        ),
        primary_key=("tenant_id", "weekly_review_version_id"),
        partition="week_start_date",
        cluster=("site_id", "status"),
    ),
}


def cadence_engine_table_ddls(dataset: str) -> dict[str, str]:
    return {name: create_table_ddl(table, dataset) for name, table in CADENCE_ENGINE_TABLES.items()}


def cadence_engine_merge_statements(dataset: str) -> dict[str, str]:
    return {name: merge_statement(table, dataset) for name, table in CADENCE_ENGINE_TABLES.items()}
