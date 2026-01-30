# RBAC Matrix (per-site with cross-site roles)

Hospo-OS access control is **per-site** by default, with optional tenant-wide roles.

## Core roles

- **Owner (tenant-wide):** full visibility + approvals across all sites.
- **Ops/Area Manager (tenant-wide):** operational visibility across sites; approvals as configured.
- **Exec Chef (tenant-wide):** BOH + margin + prep visibility across sites.
- **Finance / Bookkeeper (tenant-wide):** finance + invoices + VAT + overhead visibility; may be external.
- **GM (site-scoped):** full operational visibility for their site; approvals for site actions.
- **Head Chef (site-scoped):** BOH + margin + prep for their site; approves BOH tasks.
- **Reservations Manager (site-scoped):** reservation/YRO visibility; approves availability/channel changes.
- **Marketing Manager (tenant-wide):** demand/marketing visibility; campaign approvals.
- **Facilities Manager (tenant-wide):** facilities + utilities visibility; maintenance approvals.
- **Staff (site-scoped, optional):** limited tasks assigned to them; no financial visibility.

## Permission categories

- **View:** read-only access to dashboards and insight/task lists.
- **Approve:** can approve agent-recommended tasks/actions.
- **Configure:** can change thresholds, mappings, onboarding settings.
- **Execute:** can trigger or perform actions in downstream systems (rare; usually via approval workflow).

## Default matrix (recommended)

| Role | Scope | Finance (Controller/Overhead) | Margin/Prep | Live Ops | Reservations (YRO) | Labour | Marketing | Facilities | Compliance |
|---|---|---|---|---|---|---|---|---|---|
| Owner | Tenant | View/Approve/Configure | View/Approve | View | View/Approve | View/Approve | View/Approve | View/Approve | View/Approve |
| Ops/Area Manager | Tenant | View | View | View/Approve | View | View/Approve | View | View | View |
| Exec Chef | Tenant | View (limited) | View/Approve/Configure | View | View | View | View | View | View/Approve |
| Finance / Bookkeeper | Tenant | View/Approve/Configure | View (limited) | View (limited) | View (limited) | View | View (limited) | View | View (limited) |
| GM | Site | View/Approve (site) | View/Approve (site) | View/Approve (site) | View/Approve (site) | View/Approve (site) | View (site) | View/Approve (site) | View/Approve (site) |
| Head Chef | Site | View (limited) | View/Approve/Configure (site) | View (limited) | View (limited) | View (limited) | View (limited) | View | View/Approve |
| Reservations Manager | Site | View (none) | View (none) | View (limited) | View/Approve/Configure (site) | View (none) | View (none) | View (none) | View (limited) |
| Marketing Manager | Tenant | View (limited) | View (limited) | View | View | View | View/Approve/Configure | View | View |
| Facilities Manager | Tenant | View | View | View | View | View | View | View/Approve/Configure | View/Approve |
| Staff (optional) | Site | View (none) | View (tasks only) | View (none) | View (none) | View (own shifts) | View (none) | View (none) | View (tasks only) |

## Data minimisation defaults

- Guest allergy **details** are **not stored long-term**; pulled on-demand near service (see security_privacy.md).
- PII access is restricted to roles that need it (typically Owner/GM/Reservations Manager) and is time-bounded where possible.
- Financial PDF invoices are restricted to finance roles + owner, unless explicitly enabled.

PRDs MUST implement these defaults and allow overrides per tenant (with audit logging).

---

## Additions (2026-01-16) — Task & Action Management (Action Hub)

Action Hub introduces **Task Candidates** (triage queue) and adds stricter expectations around task ownership and follow-through.

### Task visibility (default)
- **GM (site-scoped):** view all tasks and candidates for their site.
- **Owner (tenant-scoped):** view all tasks and candidates across sites.
- **Ops/Area Manager / Ops Director (tenant-scoped):** view all tasks and candidates across sites.
- **Head Chef / Bar Manager / Finance (role-scoped):** view tasks assigned to their role; may view related candidates if explicitly routed to them.

### Task permissions (default)
| Capability | Owner | Ops/Area Manager | GM | Head Chef / Bar Manager / Finance | Staff |
|---|---|---|---|---|---|
| Create Task (dashboard) | Yes | Yes | Yes | Yes (role-scoped) | No (v0.1) |
| Create Task Candidate | Yes | Yes | Yes | Yes (role-scoped) | No (v0.1) |
| Triage candidates (accept / dismiss / merge) | Yes | Yes | Yes | No | No |
| Reassign task role / due date | Yes | Yes | Yes | No (unless task assigned to their role) | No |
| Mark in_progress / blocked | Yes | Yes | Yes | Yes (their tasks) | No |
| Mark resolved / dismissed | Yes | Yes | Yes | Yes (their tasks) | No |
| View evidence bundle | Yes | Yes | Yes | Yes (their tasks; plus any explicitly shared) | No |

Notes:
- v0.1 is **management-only** by product decision; Staff involvement can be added later with explicit onboarding (device/identity constraints).
- Approval requirements are driven by the task itself (e.g., agent-proposed tasks). Action Hub does not encode spend limits.


---

## Additions (2026-01-26) — Telegram-first command permissions

These clarifications apply to Telegram-first pilots (D-050):

- **/bind (chat → site binding):** Owner / Ops Director / GM only (site-scoped). Bot must refuse attempts by other roles and log in audit_log.
- **/triage (candidate triage):** GM / Head Chef (bucket-dependent) and above; Staff role not included in v0.2 default.
- **/mytasks:** Any onboarded management role may view their own assigned tasks; visibility still enforced by site scope and category rules.


---

## Additions (2026-01-26) — Cadence Engine permissions (Telegram-first)

Cadence Engine is **management-only** in v0.1 pilots.

### Cadence permissions (default)

| Capability | Owner | Ops/Area Manager | GM | Head Chef | AGM / Sous (if configured) |
|---|---|---|---|---|---|
| Claim shift report in group | Optional | Optional | Yes | Yes (BOH / split) | Yes (if enabled) |
| Submit shift report (single) | Yes | Yes | Yes | Yes | Yes (if enabled) |
| Submit FOH section (split) | Yes | Yes | Yes | Optional | Yes (if FOH lead) |
| Submit BOH section (split) | Yes | Yes | Yes | Yes | Yes (if enabled) |
| View all shift reports for site | Yes | Yes | Yes | BOH-only by default | Optional |
| Submit weekly forecast | Yes | Yes | Yes | No (default) | Optional (if configured) |
| Approve/reject weekly forecast (if enabled) | Yes | Yes | Optional | No | No |
| Submit weekly review | Yes | Yes | Yes | Optional | Optional |
| Approve weekly review (if enabled) | Yes | Yes | Optional | No | No |

Notes:
- Role mappings vary by client and are configurable; defaults above are starting points only.
- If a user presses a claim/approve button without permission, the bot must refuse and DM a clear explanation (with audit log entry).

---

## Additions (2026-01-26) — Organisational Memory permissions (org_memory)

Organisational Memory is **management-only** in v0.1 pilots.

### Org Memory permissions (default)

| Capability | Owner | Ops/Area Manager | GM | Head Chef | AGM / Sous (if enabled) |
|---|---|---|---|---|---|
| Ask questions in Telegram DM (`/ask`) | Yes | Yes | Yes | Yes (BOH scope) | Optional |
| View sources/citations for answers | Yes | Yes | Yes | Yes (BOH scope) | Optional |
| Search operational notes (shift reports / weekly reviews) | Yes | Yes | Yes | BOH-only by default | Optional |
| Search task history (Action Hub) | Yes | Yes | Yes | Role-scoped by default | Optional |
| Upload knowledge docs (SOPs/handbooks) | Yes | Yes | Yes (site) | Optional (BOH SOPs) | No (default) |
| Manage doc visibility (roles / site scope) | Yes | Yes | Yes (site) | No | No |
| Create task from answer | Yes | Yes | Yes | Yes (BOH tasks) | Optional |
| Create knowledge-gap candidate/task | Yes | Yes | Yes | Yes (BOH SOP gaps) | Optional |
| View query/usage analytics | Yes | Yes | Optional (site) | No | No |

Notes:
- Finance/HR sources are restricted and **disabled by default**; enabling requires explicit config and appropriate role access.
- If a user attempts a forbidden action, the bot must refuse with a clear explanation and log an audit entry.

---

## Additions (2026-01-27) — Telegram identity binding + whitelist baseline (v0.1)

### Baseline rule
A Telegram user must be explicitly bound to a Hospo-OS user record (employee) before they can:
- create tasks/candidates,
- triage/approve,
- view sensitive operational/financial data,
- submit shift reports.

### How users become bound
- Binding is performed via **single-use invite tokens** (Telegram deep-link `/start <token>`), created by:
  - `provider_onboarding_admin` (during onboarding), or
  - `client_admin` (BAU staff changes).

### Minimum enforcement requirement
- Maintain a canonical mapping table: `user_role_mappings` (or equivalent) containing:
  - `telegram_user_id`, `tenant_id`, `hospo_user_id`, `roles`, `site_ids`, `active`.
- If `active=false` or mapping missing, the bot must:
  - ignore sensitive callbacks,
  - respond only with a non-sensitive “not onboarded” message to `/start`,
  - never reveal tenant/site information in group chats.

### Telegram admin commands (v0.1)
- `/invite_staff` (client_admin, provider_onboarding_admin): generate invite link with role + site scope.
- `/revoke_invite` (client_admin, provider_onboarding_admin): revoke unclaimed invite.
- `/deactivate_user` (client_admin, provider_onboarding_admin): deactivate a bound user (stop DMs/reminders; prevent assignments).

---

## Additions (2026-01-30) — Onboarding operator role (provider_onboarding_admin)

The onboarding operator is a **provider-side** role with tenant-wide scope for onboarding flows.

### Onboarding permissions (default)

| Capability | Provider Onboarding Admin | Owner / Client Admin | GM |
|---|---|---|---|
| Create tenant/site + draft configs | Yes | View | No |
| Bind Telegram groups to sites | Yes | Optional (if delegated) | No |
| Create/revoke/deactivate staff invites | Yes | Yes (BAU staff mgmt) | No |
| Run connector auth/health/backfill | Yes | View status | No |
| Run cleanroom gate | Yes | View report | No |
| Activate (config pin + go-live) | Yes (approval-gated if configured) | Approve when required | No |
| View onboarding artifacts/reports | Yes | Yes | Optional (site only) |

Notes:
- Provider onboarding admins must not triage Action Hub tasks post-go-live unless explicitly granted client role.
- Client roles retain BAU staff management via `/invite_staff` and `/deactivate_staff` once live.
