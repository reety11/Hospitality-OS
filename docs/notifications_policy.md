# Notifications Policy (WhatsApp + Dashboard)

Hospo-OS is action-biased. Notifications must be **rare, high-signal**, and role-scoped.

Primary channels:
- **WhatsApp (Twilio)** for urgent / actionable items
- **Dashboard** for everything (source of truth, approvals, audit trail)

## Severity levels

- **P0 (Immediate):** critical operational/financial risk requiring action now.
- **P1 (Same-day):** important issues that should be handled today.
- **P2 (Digest):** non-urgent opportunities, watchlists, and trends.
- **P3 (Info):** low-importance system notices (usually dashboard only).

## Default quiet hours

- 23:00–07:00 (local site time): WhatsApp only for **P0**.
- P1/P2 are queued for the morning digest unless explicitly overridden.

## During-service behavior (premium casual + fine dining)

- **Service Sentinel**: allowed to send P0/P1 WhatsApp during service hours.
- **Reservations YRO**: allowed to send operational P0/P1 during service if it affects tonight’s seating/availability.
- All other agents: default to dashboard + next-morning digest unless explicitly high-risk (e.g., freezer failure alert from Facilities).

## Rate limits & bundling

- Per role per site: max **3 WhatsApp messages per hour**, unless P0.
- Bundle similar items into one message with a single primary CTA.
- Deduplicate repeated alerts with an idempotency key.

## Message format (WhatsApp)

Each message must include:
- **What happened** (1 sentence)
- **Why it matters** (impact in £ or service risk)
- **Recommended next action** (one step)
- **Approve link** (if needed) or **Dashboard link**
- **Evidence link(s)** (GCS/BQ references) where appropriate

Keep messages short (< ~1200 characters) and avoid tables.

## Approval routing

- Actions with operational/financial risk require approval in the dashboard.
- WhatsApp message should link to an approval page with:
  - recommendation
  - evidence
  - guardrails/constraints
  - approve / reject / snooze options

## Examples

**P0 (service):**
"Kitchen backlog suggests mains will run 25–35 mins (norm 15). Risk: 3 tables. Action: GM to touch tables + offer round. Approve comps? [link]"

**P1 (finance):**
"New recurring charge detected: £299/mo software subscription (not seen last 6 months). Action: confirm/kill. Evidence: invoice PDF [link]. Approve task? [link]"

**P2 (margin):**
"Weekly menu engineering: 2 items are high popularity / low CM. Opportunity: +£420/mo if price +£1. See pack. [link]"

PRDs MUST implement notification policies and allow per-tenant overrides.
---

## Additions (2026-01-12) — Virtual Controller v0.1 notification rules

### Finance during-service rule (default)
- Default behaviour during service: **send P0**, **queue P2/P3**, and allow selected **P1** categories if enabled.
- Default allowed P1 categories during service:
  - `grn.under_delivery` (delivery discrepancy requires immediate action)
  - `invoice.missing_from_statement` (optional; can be queued if noisy)
- Everything else queues until after service end time (site-configured).

### Virtual Controller severity mapping (default)
- **P0:** VAT due within 2 days *and* buffer risk; urgent cashflow risk that requires action now.
- **P1:** New/changed recurring charge; suspected duplicate invoice; supplier statement indicates missing invoices; GRN under-delivery discrepancy.
- **P2:** Weekly overhead outlier watchlist; supplier cadence missing/coverage warnings.
- **P3:** Ingestion/extraction failures that require platform/admin attention (dashboard only unless persistent).

### Context requirements (non-negotiable)
All Virtual Controller WhatsApp messages must include:
- What happened (one sentence)
- Why it matters
- Estimated impact in £ (and % of sales where available)
- What to do next (clear action)
- Evidence link(s) to the dashboard task (and PDF evidence where role permits)


---

## Additions (2026-01-13) — Margin Guardian v0.1 notification rules

### Margin during-service rule (default)
- Default behaviour during service: **send P0 only**, queue **P1/P2** until after service windows (site-configured).
- Rationale: margin notifications are rarely urgent during service and create distraction.

Config override:
- `site_config.notification_policy.allow_margin_p1_during_service` (default false)

### Margin Guardian severity mapping (default)
- **P0:** Rare. Immediate supply/price shock affecting near-term service decisions (e.g., critical ingredient price spike + low stock, requiring immediate buy/86 decision).
- **P1:** Material margin variance driver or price creep meeting configured thresholds (see `margin_guardian_config.notifications.*` and `price_tracking.*`).
- **P2:** Weekly margin pack, daily watchlist, mapping backlog nudges, recipe coverage gaps, stock-count anomaly findings (unless material enough for P1).

### Context requirements (non-negotiable)
All Margin Guardian WhatsApp messages must include:
- What happened (one sentence)
- Why it matters (link to GP/£ impact)
- Estimated impact in **£** (and % of sales when available)
- What to do next (clear action)
- Link to dashboard task/pack + evidence bundle references
- Coverage caveat when showing invoice-adjusted numbers (e.g., “Invoice-adjusted coverage: 35%”)
---
## Additions (2026-01-13) — Margin Guardian baseline-adaptive alerting + low-sales menu surfacing

### Baseline-adaptive thresholds (default)
Per decision **D-038**, Margin Guardian does **not** rely on fixed absolute £ thresholds by default.
Instead:
- When sufficient history exists, thresholds adapt per site using historical distributions:
  - **P1:** approx p95 of historical variance distribution
  - **P2:** approx p90 of historical variance distribution
- When history is insufficient (“cold start”), defaults fall back to:
  - **P1:** ≥ 3.0pp OR ≥ 2% of sales
  - **P2:** ≥ 2.0pp OR ≥ 1% of sales
All values are configurable via:
- `docs/schemas/margin_guardian_config.schema.v0.2.json`

### Menu low-sales candidates
Per decision **D-039**, menu engineering must surface low-sales candidates even when sample size is low.
Default behaviour:
- Use the 28-day window as primary operational view.
- Items below sample threshold are still analysed and shown as low-sales candidates when low volume + low contribution (percentile-based).
- Prefer bundling into weekly packs (P2) rather than immediate alerts unless other thresholds are breached.
---

## Addendum (2026-01-13) — Margin Guardian price creep materiality calibration

Price creep notifications must scale across site sizes. **Absolute £ thresholds are not canonical defaults**.

### Source of truth
- Unit costs come from **invoice-derived costs** (Virtual Controller invoice dataset), not manual price lists in procurement tools.
- Quantity basis for impact estimation prefers inventory purchase/receipt quantities; invoice quantity is a fallback.

### Default surfacing behaviour
- **Daily digest** (default 09:00 local) bundles price creep items into a single watchlist per site.
- Alerts are **increases-only** by default. Price decreases are shown as “wins” in dashboard/weekly packs (no alerts unless enabled).

### Materiality is % of sales (size-normalised)
Price creep alerting uses **impact_pct_sales**:

> impact_pct_sales = expected_weekly_impact_gbp / avg_weekly_fnb_sales_gbp

Where expected_weekly_impact_gbp is estimated from (Δ unit cost × typical weekly quantity).

### Volatility handling (noise control)
For volatile items (e.g., fish/produce), defaults require persistence:
- An increase must appear on **2 consecutive invoices** before alerting eligibility.
- “Volatile” may be auto-detected via unit-cost coefficient of variation (CV) over recent invoices, or via an explicit category list (tenant-configurable).

### Defaults (PROPOSED starting points)
Because operators are initially unsure of ideal values, the following are **starting defaults** and should be tuned during pilots:
- P1 if single item impact ≥ 0.20% of weekly F&B sales OR total impact ≥ 0.50%
- P2 if single item impact ≥ 0.10% OR total impact ≥ 0.25%
- min % increase: 8%
- min confidence: 0.85

All are configurable under:
- `tenant_config.agents.margin_guardian.price_creep` (see `docs/schemas/margin_guardian_config.schema.v0.4.json`)

---

## Additions (2026-01-16) — Action Hub v0.1 notification rules

Action Hub notifications are designed to **drive completion** without creating admin overhead.

### Action Hub during-service rule (default)
- Default behaviour during service: **send P0 only**, queue **P1/P2/P3** until after service windows (site-configured).
- Rationale: task reminders during service create distraction and are ignored.

Config overrides (all optional):
- `site_config.notification_policy.allow_action_hub_p1_during_service` (default false)

### Action Hub message types
- **P2:** Weekly digest (bundled) per role/site including:
  - top tasks (WIP-limited, default 20)
  - overdue tasks always included
  - tasks becoming due within the configured due-soon window
  - link to dashboard task list + evidence bundles
- **P2:** Weekly candidate triage reminder (GM by default) if new Task Candidates exist.
- **P1:** Due-soon nudge (optional) if a task is due within the configured nudge window and has had no meaningful update since last digest.
- **P1/P0:** Escalation message when a due-soon/overdue task remains stale beyond the configured grace window; severity maps to the underlying task severity.

### Acknowledgement handling
- Action Hub uses **due-date aware acknowledgement** (D-047):
  - acknowledgement is required only when a task is **due-soon** or **overdue**
  - acknowledgement is **implicit** via meaningful updates
  - no separate WhatsApp message is sent solely to ask for acknowledgement by default

### Context requirements (non-negotiable)
All Action Hub WhatsApp messages must include:
- What needs doing (clear)
- Why it matters (risk/impact; may be £0 for operational hygiene)
- Recommended next step (one step)
- Link to the dashboard view
- Evidence link(s) (source message IDs / meeting note references) where available


**Config note (2026-01-16):** For Action Hub, during-service overrides live under:
- `site_config.agents.action_hub.service_window_messaging.allow_p1_during_service`
(and related fields in `docs/schemas/action_hub_site_overrides.schema.v0.1.json`).


---

## Additions (2026-01-26) — Telegram-first messaging policy

For v0.1 pilots (D-050), Telegram is the primary operator channel. The same severity + quiet-hours + bundling rules apply; the channel changes as follows:

- **Default target is Telegram DM**, not group chats:
  - Tasks, reminders, check-ins, and confirmations are delivered to the relevant role-holder(s) in DM.
  - Group chats are used only for minimal acknowledgements (optional) and for workflows explicitly designed for groups (e.g., shift-report claiming), to avoid noise.

- **Inline buttons are the default interaction model**:
  - Common actions should be one-tap: Confirm/Create, Complete, Blocked, Add update, Request reassign.
  - Buttons must map to deterministic state transitions and be idempotent on callback_query.id.

- **Editable messages for lists**:
  - `/mytasks` and `/triage` should render as a single editable message with pagination buttons to prevent long message spam.

- **Pinned messages (optional)**:
  - If enabled and the bot has permission, certain prompts (e.g., shift report claim prompt) may be pinned until resolved, then unpinned.
  - Pinned behaviour is disabled by default to avoid disrupting established chat norms.

- **Deep links**:
  - When a dashboard view is required (evidence review, approvals), include a deep link in the Telegram message CTA, consistent with RBAC.

- **Privacy**:
  - Do not post task details into busy group chats by default; avoid leaking finance/HR info across roles.


---

## Additions (2026-01-26) — Cadence Engine (shift reports, forecasting, weekly review)

### Cadence notification principles
- **DM-first** for anything that requires action or confirmation.
- **Group chats** are used mainly for *claim prompts* (shift reports) and optionally a short “submitted” acknowledgement.
- **During-service gating:** shift report prompts may appear during service (because the goal is to finish before people go home), but reminders should be minimal and configurable.

### Shift report notifications (default)
- **T-45 mins (before scheduled end):** post claim prompt in site managers group.
  - If `prompt_pin_enabled=true` and bot has permission, **pin** until a section is submitted or deadline passes.
- **On claim:** DM the claimant with “Start report” button; do **not** spam the group.
- **Claim hold:** if claimed but not started within `claim_hold_mins`, send a gentle DM to claimant and re-open the claim prompt.
- **Deadline - 60 mins (default):** DM GM if report unsubmitted/partial.
- **At deadline (02:00 local default):** DM GM with status (submitted, partial, missed). No further nags by default.

### Forecasting notifications (default)
- Weekly prompt to managers via DM with a deep link to forecast entry page.
- If approvals are enabled:
  - DM approver with Approve/Reject buttons.
  - Rejections must include a comment; DM submitter with the comment and a resubmit link.

### Weekly review notifications (default)
- Weekly prompt via DM on configured schedule.
- One gentle nudge next day if missed, then stop (avoid “policing”).

---

## Additions (2026-01-26) — Organisational Memory notification posture

Org Memory is **primarily request/response**.

Defaults:
- **No proactive messages** to site teams in v0.1 (avoid noise).
- **Replies are delivered in Telegram DM** only when a user asks a question (or taps a button).
- **Ingestion failures** may create **P2 dashboard notices** for Owner/Provider (and optionally DM to uploader if enabled later).
- **Knowledge gaps** are handled as Action Hub candidates/tasks (triage-driven), not as broadcast alerts.

## Additions (2026-01-27) — Quiet-hours config fields (canonical)

Quiet hours and queueing are now defined in config schemas:

- `tenant_config.notification_policy.quiet_hours`
  - `enabled` (bool)
  - `start_local` (HH:MM)
  - `end_local` (HH:MM)
  - `bypass_severities` (default: P0 only)

- `tenant_config.notification_policy.queue_outside_quiet_hours`
  - `enabled`
  - `strategy` = `send_at_end_of_quiet_hours` | `send_at_digest_time` | `drop`
  - `digest_time_local`

Optional per-site overrides live in:
- `site_config.notification_policy` (same fields; partial overrides allowed)

**Implementation contract:** All outbound notifications (alerts, check-ins, reminders) must pass through a deterministic notifier that:
- checks effective quiet hours (tenant + site override),
- queues non-bypass severities,
- delivers queued items at the configured digest/send window,
- records delivery attempts in audit/event logs.

Shift-report prompts are scheduled by Cadence Engine workflow timing and are not automatically delayed by quiet hours unless explicitly configured in that workflow.


---

## Addendum 2026-01-27 — Alerts Inbox escalation and unread reminders
- Alerts live in the Action Hub **Inbox (Alerts)** and are distinct from tasks.
- For configured P1 alert severities (default: safety + urgent margin), if an alert remains **NEW** beyond `p1_unread_reminder_after_hours`, the system sends a **single reminder DM** with a button to open Inbox.
- Optional escalation can reassign/notify a configured role if still unread after `p1_unread_escalate_after_hours`.
- Reminders respect `tenant_config.notification_policy.quiet_hours` unless `bypass_severities` includes the alert severity.


---

## Telegram-first v0.1 override
For v0.1 pilots (D-050), the canonical notification policy is:
- `docs/notifications_policy_telegram_first_v0.1.md`

This file contains legacy WhatsApp-first language and should not be used as the implementation contract for v0.1.

---

## Additions (2026-01-30) — Onboarding notifications (Telegram-first)

Onboarding notifications are **Telegram-first** and targeted to the provider onboarding operator.

Defaults:
- **Primary channel:** Telegram DM to `provider_onboarding_admin`; dashboard remains the system of record.
- **Group usage:** limited to site binding confirmation and permission checks (no onboarding broadcasts).
- **WhatsApp:** optional/disabled for v0.1 onboarding flows.

### Onboarding event notifications (default)
- **Invite created/claimed/revoked:** DM provider onboarding admin; claim also DM the user with confirmation.
- **Group bound:** DM provider onboarding admin with group_type + site; optional short confirmation in the bound group.
- **Connector auth success/failure:** DM provider onboarding admin; failures are P1 and may bypass quiet hours if configured.
- **Backfill completed:** DM provider onboarding admin with window + counts; digestable if multiple runs.
- **Gate passed/failed:** DM provider onboarding admin with report link; failures may notify Owner/Client Admin if configured.
- **Activation completed:** DM provider onboarding admin and Owner/Client Admin with pinned config versions.

Quiet hours apply by default per `tenant_config.notification_policy`, except when severities are configured to bypass (e.g., gate failure).
