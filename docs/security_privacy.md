# Security & Privacy Notes (UK / GDPR)

This is a pragmatic summary for Hospo-OS agents.

## Roles
- Your client is the **data controller** for guest/staff data.
- Hospo-OS is a **data processor** (you must use a DPA in client onboarding).

## Key risk areas
1) **Guest PII** (names, email, phone)  
2) **Allergy information** (often special category / health-related; handle with extra care)  
3) **Staff performance** (employment/HR implications)

## Recommended posture (v1)
- Store **minimal guest PII** in BigQuery; prefer storing:
  - platform guest ID
  - hashed identifiers (email hash) for dedupe
  - visit history/metrics aggregated
- For allergies:
  - Prefer **fetch-on-demand** from reservations system at service time, cache with TTL hours/days.
  - Avoid persisting free-text allergy details unless required; if required, encrypt and restrict access.
- Maintain audit logs for:
  - who approved what action
  - what data supported the recommendation
  - what was sent to WhatsApp

## Deletion/retention
- Support tenant-level deletion (end of contract).
- Support individual data subject deletion requests where feasible (guest/staff).
- Use partitioned tables and TTL where possible.

---

## Additions (2026-01-27) — Telegram auth baseline + signed URL policy (v0.1)

### Telegram user authorization baseline
- The system maintains an explicit whitelist/mapping of `telegram_user_id` → `tenant_id` → `hospo_user_id` with assigned roles and site scopes.
- The bot must ignore or return only non-sensitive guidance to any Telegram user that is not active/bound.
- All bindings, invites, and deactivations must be audit-logged.

### Signed URL policy for stored artifacts (invoices, attachments, audio)
- Store raw payloads and attachments in GCS.
- Persist only storage URIs (e.g., `gs://bucket/path`) in BigQuery records.
- Generate signed URLs on-demand for dashboard views using short TTL:
  - Default TTL: `tenant_config.storage_security.signed_url_ttl_seconds` (default 3600 seconds).
- Never store signed URLs in BigQuery (avoid leakage and expired links).

### Finance connector scope
- Xero scopes must be read-only in v0.1 (no write-back).
- Any future write-back requires explicit product decision + separate service account permissions.
