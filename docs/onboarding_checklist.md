# Client Onboarding Intake (Minimum)

## 1) Business & operating model
- Sites, opening hours, service styles (lunch/dinner), covers targets
- Approval roles: owner/GM/head chef/executive chef
- VAT status, reporting cadence (daily/weekly/month end)
- VAT scheme (standard / cash accounting / flat rate / annual accounting) + filing frequency (monthly/quarterly)
- VAT due date mechanics (direct debit or manual), and which bank account pays VAT
- Whether service charge is treated as vatable in your setup (confirm with accountant)

## 2) Systems access
- POS: Lightspeed/Toast credentials + API access
- Reservations: OpenTable/SevenRooms API access
- Accounting: Xero OAuth connection
- Inventory/Procurement: MarketMan/Fourth API access
- Workforce: Rotaready/Fourth access
- Marketing: Mailchimp/Airship access

## 3) Data pathways
- Invoice PDFs: preferred ingestion method (email forward, shared inbox, Dext/Hubdoc export, manual upload)
- Existing exports (CSV), if APIs limited

## 4) Golden rules (initial targets)
- Prime cost targets (food %, labour %), service standards
- Materiality thresholds for alerts (absolute + % + per-cover)
- Guardrails for auto-actions

## 5) Compliance
- HACCP process/app, required logs and evidence

---

## Addendum (2026-01-12) — Onboarding outputs are config files

Onboarding should produce machine-readable configuration that matches the canonical schemas:
- Tenant config: `tenant_config.json` validated against `docs/schemas/tenant_config.schema.json`
- Site config(s): `site_config_<site_id>.json` validated against `docs/schemas/site_config.schema.json`

Operator “golden rules” should be captured as config values (thresholds, quiet hours, routing), not only in prose.
## Addendum (2026-01-13) — Config outputs must validate against v0.2 schemas

Per decision **D-037**, onboarding must produce:
- a tenant configuration JSON validating against `docs/schemas/tenant_config.schema.v0.2.json`
- a site configuration JSON per site validating against `docs/schemas/site_config.schema.v0.2.json`

Agent-specific knobs must be filled under `agents.<agent_id>` as applicable (e.g., `agents.margin_guardian`).


---

## Addendum (2026-01-13) — Core config schema version bump to v0.3

Onboarding outputs should validate against the latest core schemas:

- Tenant configuration JSON validating against `docs/schemas/tenant_config.schema.v0.3.json` (or `docs/schemas/tenant_config.schema.latest.json`)
- Site configuration JSON per site validating against `docs/schemas/site_config.schema.v0.3.json` (or `docs/schemas/site_config.schema.latest.json`)

Notes:
- Existing v0.2 configs remain valid; v0.3 introduces improved Margin Guardian menu calibration (D-040) while remaining backward compatible for most fields.
