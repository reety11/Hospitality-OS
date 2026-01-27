# Action Hub — Triage Routing Table (v0.1) — Telegram‑First (2026‑01‑23)

This document defines **who triages TaskCandidates** in Hospo‑OS v0.1, by category, with clear fallbacks.

It is designed to satisfy the key requirement:
- **Provider does not triage tasks** post‑onboarding. Client team owns triage.

This routing applies to **TaskCandidates** created from:
- Shift report Follow‑ups / Actions (Cadence Engine)
- Virtual Controller finance alerts/clarifications
- Memory “insight candidates” (if enabled)
- Any other low‑confidence feeds

It does **not** apply when a manager explicitly creates a task (manual create / confirmed bot-tag / confirmed email-to-task). In those cases, the confirming manager is effectively doing the triage.

---

## 1) Definitions (plain English)

### Triage vs Ownership vs Assignment
- **Triager**: decides “is this real work?”, adds missing fields, and chooses who should own it + when it’s due.
- **Task owner**: the person accountable end‑to‑end for completion.
- **Checklist/step assignee**: someone asked to complete a step inside a task.

### Role collapse reality
In small groups, multiple roles may be the same human (e.g., GM is also “Facilities” and “Finance contact”). Routing still works because it falls back to GM.

---

## 2) Roles used in v0.1

These are “routing roles” (they map to real users per tenant/site):
- **GM/AGM** (site ops leader)
- **Head Chef / BOH Lead** (kitchen leader)
- **Ops Manager** (multi‑site ops lead; optional)
- **Finance Contact** (accounts/finance lead; optional)
- **Facilities Contact** (maintenance lead; optional)
- **Marketing Contact** (optional)
- **Owner / Ops Director** (escalation only; optional)

---

## 3) Default routing rules (global)

### Rule R1 — If the primary triage role is missing
Fallback chain:
1) Primary triage role for that category (if set)
2) Secondary triage role (if set)
3) **GM/AGM (site)**
4) **Ops Manager (tenant)**
5) **Owner/Ops Director (tenant)**

### Rule R2 — Site vs tenant scope
- Most triage is **site‑scoped** (GM/Head Chef).
- Finance and policy decisions are often **tenant‑scoped** (Finance Contact / Ops Manager).

### Rule R3 — Triage inbox delivery
Triagers receive candidates in their Telegram DM:
- “Triage queue” view with pagination
- each card shows evidence + quick actions: Create task / Dismiss / Snooze / Ask clarification

---

## 4) Category → triager mapping (default table)

| Category | Primary triager | Secondary triager | Typical task owner | Notes |
|---|---|---|---|---|
| **Kitchen / BOH execution** | Head Chef / BOH Lead | GM/AGM | Head Chef | Covers quality, timing, menu execution, BOH process fixes |
| **Procurement / Stock** | Head Chef / BOH Lead | GM/AGM | Head Chef | Stockouts, par levels, ordering issues |
| **Supplier / Delivery** | Head Chef / BOH Lead | GM/AGM | Head Chef or GM | Delivery issues often BOH-led; GM may own if commercial dispute |
| **FOH / Service** | GM/AGM | Ops Manager | GM/AGM | Guest experience, service flow, FOH process |
| **Guest incident / Complaints** | GM/AGM | Ops Manager | GM/AGM | Major incidents may escalate to Ops Director |
| **Staffing / People** | GM/AGM | Ops Manager | GM/AGM | Includes rota cover, sickness patterns, training needs |
| **Maintenance / Facilities** | Facilities Contact (if exists) | GM/AGM | Facilities or GM | If no facilities role, GM triages and may assign steps |
| **Compliance / Safety** | GM/AGM | Ops Manager | GM/AGM | Safety‑risk items should bypass snooze defaults and escalate earlier |
| **Finance / Clarification** | Finance Contact (tenant) | GM/AGM | Finance Contact or GM | Provider is not triager; finance contact can request evidence/answers |
| **Marketing / Content** | Marketing Contact | GM/AGM | Marketing Contact | In small teams, GM owns and assigns BOH step “prep dishes for shoot” |
| **Admin / Misc** | GM/AGM | Ops Manager | GM/AGM | Catch‑all category |

**Implementation note:** “Typical task owner” is a suggestion. Triager always decides final owner.

---

## 5) Special handling rules

### 5.1 Tasks created by managers (no triage queue)
If a manager confirms a task draft (from bot-tag or email-to-task), the system:
- creates the task immediately
- assigns owner based on triager choice in the confirmation card (default = suggested owner; editable)
- does **not** send it into a separate triage queue (to avoid double-handling)

### 5.2 Requests for reassignment (“Not mine”)
When an assignee taps “Request reassignment”:
- the request routes to:
  1) the original creator/requester (if known), otherwise
  2) the category triager (from this table), otherwise
  3) GM fallback

The triager can:
- keep assigned
- reassign to person/role
- convert to checklist step under a different owner
- cancel task (if inappropriate)

### 5.3 Finance clarifications during onboarding vs BAU
- During onboarding, provider may assist mapping decisions **inside the onboarding workflow**.
- Post-onboarding (BAU), Action Hub triage remains **client-owned** (Finance Contact or GM fallback).

### 5.4 Duplicate candidate reduction (optional but recommended)
If multiple candidates look similar (same category + similar title + same site within 7 days):
- show “possible duplicate” tag in triage
- allow “merge” or “dismiss as duplicate”

This reduces triage load without requiring complex automation.

---

## 6) What we need to configure per tenant/site (onboarding checklist)

For each **site**:
- GM/AGM users
- Head Chef / BOH Lead user(s)
- Managers group chat ID (Telegram)
- Report pool users (for Cadence escalations)

For the **tenant**:
- Ops Manager (optional)
- Finance Contact (optional)
- Facilities Contact (optional)
- Marketing Contact (optional)
- Owner/Ops Director (optional escalation)

---

## 7) Simple success metric (ties to your “prove it works” dashboard)
Track per triager role:
- number of candidates received
- % triaged within 24h
- candidates → tasks conversion rate
- backlog size

This proves the system is functioning (and highlights where triage is the bottleneck).

---

## 8) Open questions (only if you want to adjust defaults)
1) For **Supplier/Delivery** disputes: do you want Head Chef always triage, or GM triage for anything involving credits/claims?
2) For **Finance/Clarification**: do you expect most clients to have a dedicated finance contact, or should GM be the default in v0.1?

---

*End of routing table.*
