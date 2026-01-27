# Notifications Policy (Telegram-first + Dashboard) — v0.1
**Date:** 2026-01-27  
**Status:** Canonical for v0.1 pilots (supersedes WhatsApp-first language in older policy docs)

Hospo-OS is action-biased. Notifications must be **rare, high-signal**, and role-scoped.

Primary channels for v0.1:
- **Telegram** (DM + selected group threads) for operator interaction
- **Dashboard** for oversight, approvals, and historical audit

---

## 1) Operator UX entry point (Telegram)
In Telegram **DM**, the bot maintains a **pinned Home Panel** message with buttons:
- **To‑Do** (Tasks assigned to you)
- **Inbox** (Review + Alerts)
- **Create Task** (Managers only)
- **Help**

Commands (/todo, /inbox) exist as fallbacks but are not required.

---

## 2) Two-surface model
- **To‑Do** = “things I must do” (Tasks)
- **Inbox** = “things I must decide / review” (Review + Alerts tabs)

Inbox tabs:
- **Review**: drafts, candidates, reassignment requests (everything needing sign-off)
- **Alerts**: agent-generated signals (Open before Create task)

---

## 3) Quiet hours + digest strategy
Quiet hours are configured in `tenant_config.notification_policy` with optional `site_config.notification_policy` overrides.

During quiet hours:
- Only severities in `bypass_severities` (default P0) may deliver immediately.
- Everything else queues.

Flush behaviour:
- When queued items flush, send **one digest DM per user** (not a wall of messages) with:
  - counts (tasks due, alerts, review items)
  - buttons: **Open To‑Do** / **Open Inbox**

---

## 4) Message header convention (Telegram)
All bot cards/lists MUST prefix the type to reduce cognitive load:
- **TASK:** includes due/check-in state
- **REVIEW:** needs decision
- **ALERT:** includes severity + “Data updated as of …”

---

## 5) Group thread behaviour
Group threads are for **capture + lightweight visibility**, not detailed workflows.

Rules:
- If bot is @mentioned to create a draft, post a short acknowledgement in the group (no sensitive details).
- Shift report claim prompts may be pinned in group if enabled in site_config.
- Finance/HR content is DM-only by default.

---

## 6) Rate limits, bundling, and safety
- Use a central notifier gate: dedupe, bundle, and enforce quiet hours.
- Prefer “You have X new items” + open buttons over multiple separate messages.
- Always include evidence links (dashboard or signed URLs) for actionable items.

---
