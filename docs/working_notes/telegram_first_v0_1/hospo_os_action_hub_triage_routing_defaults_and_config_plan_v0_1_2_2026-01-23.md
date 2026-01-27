# Action Hub — Triage Routing Defaults (v0.1) + Config Plan (2026-01-23) — v0.1.2

This document captures the **triage routing defaults** we just agreed in conversation, and how we’ll make them **easy to tweak during testing** via config (tenant defaults + per-site overrides).

> Goal: provider does not triage BAU; client roles triage within Telegram DM.

---

## 1) Locked defaults from our walkthrough

### Staffing / People
- **BOH staffing candidates → Head Chef triage**
- **FOH staffing candidates → GM triage** (default)

### Maintenance / Facilities
- **Kitchen equipment maintenance → Head Chef triage**
- FOH / general facilities issues → GM triage (default)

### Supplier / Delivery disputes that imply credits/invoices
- **Credit note / invoice dispute → GM triage** (even if a finance contact exists, GM is the default)

### Procurement / Stock (non-food)
- **Non-food procurement (cleaning/disposables/packaging) → GM triage**

### BAR workstream
- v0.1 default: **BAR routes to GM** (no separate Bar Manager/Beverage Lead role in v0.1)
  - (We still keep BAR as a workstream tag because it’s useful for reporting and future routing.)

---

## 2) Workstream/Area tags (routing dimension)

Candidates/tasks carry a single `workstream` tag:

- FOH
- BOH
- BAR
- FINANCE
- FACILITIES
- MARKETING
- ADMIN
- UNKNOWN

How it’s set (low-friction):
1) User can choose it in 1 tap during confirmation/triage (optional).
2) Split shift report source sets it (FOH section → FOH; BOH section → BOH).
3) Otherwise, best-effort inference (deterministic hints + LLM suggestion allowed, triager can override).

---

## 3) Refined routing rules (plain English)

### 3.1 Supplier / Delivery
Routing depends on **workstream** and a **finance_flag**:

- If `finance_flag=true` (credit note / invoice / dispute / refund / overcharged / claim):
  - **Triager = GM**
- Else if `workstream=BAR`:
  - **Triager = GM**
- Else if `workstream=BOH`:
  - **Triager = Head Chef**
- Else if `workstream=FOH`:
  - **Triager = GM**
- Else:
  - **Triager = GM** (safe fallback)

### 3.2 Procurement / Stock
Routing depends on **stock_type** and/or **workstream**:

- If `stock_type=BEVERAGE` or `workstream=BAR`:
  - **Triager = GM**
- If `stock_type=FOOD` or `workstream=BOH`:
  - **Triager = Head Chef**
- If `stock_type=NON_FOOD`:
  - **Triager = GM**
- Otherwise:
  - **Triager = GM**

### 3.3 Staffing / People
- If `workstream=BOH` → **Head Chef**
- Else → **GM**

### 3.4 Maintenance / Facilities
- If issue is tagged `kitchen_equipment=true` or `workstream=BOH` and category=Maintenance:
  - **Head Chef**
- Else:
  - **GM**

### 3.5 Finance / Clarification
- Default triager = **GM**
- (If a finance contact exists, we can optionally route certain finance categories to them later, but default remains GM.)

---

## 4) Fallback chain (when a role isn’t configured)

If the primary triager role resolves to “no user configured”, fallback is:

1) Primary triager (per rule)
2) GM/AGM (site)
3) Ops Manager (tenant, if configured)
4) Owner/Ops Director (tenant, if configured)

---

## 5) “Editable in testing” — Config plan (canonical approach)

These routing rules should live in config so you can tweak them quickly while testing.

### 5.1 Tenant-level defaults
`tenant_config.agents.action_hub.triage_routing`

Recommended shape (conceptual):
- `category_defaults`: category → triage_role
- `workstream_overrides`: category → workstream → triage_role
- `flags_overrides`: e.g., `finance_flag=true` → triage_role
- `fallback_chain_roles`: ordered list of roles

### 5.2 Per-site overrides (optional)
`site_config.agents.action_hub.triage_routing`

Use this if one site behaves differently (e.g., a site where Head Chef doesn’t handle staffing triage).

### 5.3 “Role resolution” mapping (also config)
These routing roles map to actual users:
- `site_roles.gm_user_ids`
- `site_roles.head_chef_user_ids`
- (later: bar_manager_user_ids, facilities_contact_user_ids, etc.)

---

## 6) Quick example (for intuition, not final schema)

```json
{
  "tenant_config": {
    "agents": {
      "action_hub": {
        "triage_routing": {
          "flags_overrides": {
            "supplier_delivery.finance_flag:true": "ROLE_GM"
          },
          "workstream_overrides": {
            "supplier_delivery": {
              "BOH": "ROLE_HEAD_CHEF",
              "BAR": "ROLE_GM",
              "FOH": "ROLE_GM",
              "UNKNOWN": "ROLE_GM"
            },
            "staffing_people": {
              "BOH": "ROLE_HEAD_CHEF",
              "DEFAULT": "ROLE_GM"
            },
            "maintenance_facilities": {
              "BOH": "ROLE_HEAD_CHEF",
              "DEFAULT": "ROLE_GM"
            }
          },
          "fallback_chain_roles": ["ROLE_GM", "ROLE_OPS_MANAGER", "ROLE_OWNER"]
        }
      }
    }
  }
}
```

---

## 7) What we do next (practically)

1) Apply these defaults into the **Action Hub workflow contract v0.1.1** (new versioned file).
2) Stress-test “triage backlog” scenarios:
   - too many candidates
   - duplicate issues
   - “request reassignment” loops
3) Add the simple “Task completion metrics” dashboard spec (value proof).

---

*End of document.*
