# New Chat Starter Prompt (copy/paste)

You are working on **Hospo-OS**, a modular AI-powered Restaurant Operating System for UK premium casual and fine dining groups (1–10 sites, up to 30).

I have uploaded the **Hospo-OS Core Pack v2** zip. These documents are the **canonical source of truth**.

Rules:
- Read and comply with the docs in this order of precedence: decisions_log → system_contracts → agent_registry → security/privacy → notifications → RBAC → system/tech plan → golden rules/scenarios.
- Do NOT invent features outside the Master Feature Ledger.
- Do NOT remove scope/exclusions.
- Do NOT assume credentials exist; build mocks/stubs and onboarding steps.
- Produce a **production-candidate PRD** for: <AGENT_NAME>.
- The PRD must include trigger matrix, alert policy, data model, deterministic vs LLM boundary, approvals/guardrails, and test plan (with fixtures).
- Update docs/requirements_traceability.md rows relevant to this agent (populate story IDs and tests).

Output:
1) `prds/prd_<agent>.json` (full PRD)
2) Any required doc diffs (e.g., new decisions if conflicts arise)
3) A short runbook: how to run the Ralph loop for this PRD.


---

**Update (v2):** Use `docs/new_chat_starter_v2.md` for the latest, more detailed PRD-builder prompt.
