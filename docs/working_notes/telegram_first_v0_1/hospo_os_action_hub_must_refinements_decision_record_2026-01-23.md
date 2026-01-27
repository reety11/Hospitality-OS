# Action Hub — v0.1 MUST Refinements Decision Record (2026-01-23)

This decision record confirms the outcome of the Action Hub “Friday Dinner Meltdown” stress test.

## Decision
The following items are **MUST for v0.1**:

1) **De-dupe within a shift report instance** before applying candidate caps.  
2) **Safety candidate special handling**:
   - safety items bypass caps
   - safety badge in triage
   - due date required on task creation
   - escalation if not triaged within a configured window  
3) **Overflow candidate** created when follow-ups exceed cap (so nothing is lost).  
4) **Workstream/Area override buttons** in triage cards (FOH/BOH/BAR/Finance/Facilities).  
5) **Request reassignment SLA**:
   - routed authority reminder if unresolved
   - (default) pause reminders for disputed assignee while request OPEN

## Notes
- All thresholds are configurable under `tenant_config.agents.action_hub` with per-site overrides.
- These changes reduce triage spam and prevent lost work without adding provider triage.

*End.*
