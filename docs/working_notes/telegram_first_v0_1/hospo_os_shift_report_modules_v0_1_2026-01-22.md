# Shift Report Templates — Module Library (v0.1 working draft, 2026‑01‑22)

This document defines a **Telegram‑friendly** shift report template system for Hospo‑OS v0.1:

- A library of pre‑built modules (“categories”).
- Tenant/site selects up to a **cap of 7** modules per wizard.
- The report can be **single** or **split FOH/BOH** (config).
- A **Follow‑ups / Actions** module is always present.
- Optional: provider uses internal “default templates” to speed onboarding (not marketed as presets).

---

## 1) Core rules

### 1.1 Module cap
- Each wizard (Single, FOH, BOH) can have **up to 7** selected modules.
- **Follow‑ups / Actions** is **always on** and does not count toward the cap.

### 1.2 Modes
- **Single report mode**: one contributor completes the selected modules.
- **Split mode**: FOH contributor completes FOH modules; BOH contributor completes BOH modules.
- One report object exists per site × service instance; sections can be authored separately.

### 1.3 Candidate creation discipline
- Nightly Action Hub candidate creation should focus on the **Follow‑ups / Actions** section.
- “No follow‑ups” must be a normal outcome.

---

## 2) Module library (v0.1 draft)

### M0 — Follow‑ups / Actions (Required)
**Applies to:** Single / FOH / BOH  
**Prompt:** “Any follow‑ups that need action?”  
**Response:** Buttons: None / Yes (voice) / Yes (text)  
If yes: capture 1–3 bullets.  
**Outputs/tags:** has_followups, followup_count, followup_source={foh|boh|single}  
**Notes:** This is the default nightly input for candidate extraction.

---

### M1 — Trading snapshot (Sales/Covers)
**Applies to:** Single / FOH  
**Prompt:** Show prefilled numbers (if available): covers, sales, reservations covers. Ask: “Anything notable about demand vs expectation?”  
**Response:** Buttons: As expected / Up / Down + optional note (voice/text).  
**Outputs/tags:** demand_flag={up|down|as_expected}; covers_source; sales_source

### M2 — Service & guest experience
**Applies to:** Single / FOH  
**Prompt:** “How was service/guest experience? Any notable issues or wins?”  
**Response:** Buttons: Smooth / Mixed / Poor + optional note.  
**Outputs/tags:** service_quality={smooth|mixed|poor}

### M3 — BOH execution & quality
**Applies to:** Single / BOH  
**Prompt:** “How was kitchen execution/quality? Any timing, quality, or comp drivers?”  
**Response:** Buttons: Smooth / Mixed / Poor + optional note.  
**Outputs/tags:** boh_quality={smooth|mixed|poor}

### M4 — Staffing / rota issues
**Applies to:** Single / FOH / BOH  
**Prompt:** “Any staffing issues today (sickness, no‑shows, weak coverage)?”  
**Response:** Buttons: None / Yes → if yes: short note + optional area buttons (FOH/BOH/Bar).  
**Outputs/tags:** staffing_issue; staffing_area

### M5 — Stockouts / 86’d items
**Applies to:** Single / BOH  
**Prompt:** “Any 86’d items or stockouts that impacted service?”  
**Response:** Buttons: None / Yes → if yes: short list.  
**Outputs/tags:** stockout; stockout_items[] (best effort)

### M6 — Supplier / delivery issues
**Applies to:** Single / BOH  
**Prompt:** “Any supplier issues (late/short/quality)?”  
**Response:** Buttons: None / Yes → if yes: supplier name + what happened.  
**Outputs/tags:** supplier_issue; supplier_name; issue_type={late|short|quality|other}

### M7 — Maintenance / facilities issues
**Applies to:** Single / FOH / BOH  
**Prompt:** “Any maintenance/facilities issues?”  
**Response:** Buttons: None / Yes → if yes: optionally attach photo + short note.  
**Outputs/tags:** maintenance_issue; severity={safety|service_impact|minor} (button)

### M8 — VIPs / notable guests
**Applies to:** Single / FOH  
**Prompt:** “Any VIPs or notable guests?”  
**Response:** Buttons: None / Yes → if yes: names/initials + notes.  
**Outputs/tags:** vip_present; vip_count (best effort)

### M9 — Guest incidents / complaints
**Applies to:** Single / FOH  
**Prompt:** “Any guest complaints/incidents (allergens, refund, major comp)?”  
**Response:** Buttons: None / Yes + severity buttons: Minor / Major.  
**Outputs/tags:** guest_incident; incident_severity

### M10 — Menu feedback & dish issues
**Applies to:** Single / FOH / BOH  
**Prompt:** “Any recurring feedback on dishes/menu?”  
**Response:** Buttons: None / Yes → if yes: short note.  
**Outputs/tags:** menu_feedback; dish_names[] (best effort)

### M11 — Marketing / content capture
**Applies to:** Single / FOH  
**Prompt:** “Any photos/content captured today?”  
**Response:** Buttons: Yes / No → if yes: attach images.  
**Outputs/tags:** content_captured; content_count

### M12 — External factors (events/weather/transport)
**Applies to:** Single / FOH  
**Prompt:** “Any external factors (event, weather, transport) that impacted trade?”  
**Response:** Buttons: None / Yes → if yes: short note + factor type button.  
**Outputs/tags:** external_factor; factor_type={event|weather|transport|other}

### M13 — Compliance / safety
**Applies to:** Single / FOH / BOH  
**Prompt:** “Any compliance/safety issues today?”  
**Response:** Buttons: None / Yes + severity: Safety risk / Non‑urgent.  
**Outputs/tags:** compliance_issue; severity

### M14 — Cash / POS issues
**Applies to:** Single / FOH  
**Prompt:** “Any POS/payment/cash‑up issues?”  
**Response:** Buttons: None / Yes → short note.  
**Outputs/tags:** pos_issue; payments_issue

---

## 3) Internal defaults (provider onboarding templates)

These are internal “starting points” to reduce onboarding time. They are not marketed as rigid presets.

### Default A — Premium casual (single)
- M1 Trading snapshot
- M2 Service experience
- M3 BOH quality
- M4 Staffing
- M7 Maintenance
- M12 External factors
- M9 Incidents
- M0 Follow‑ups (required)

### Default B — Fine dining (split)
**FOH:**
- M1 Trading snapshot
- M2 Service experience
- M8 VIPs
- M9 Incidents
- M12 External factors
- M11 Content capture
- M4 Staffing
- M0 Follow‑ups (required)

**BOH:**
- M3 BOH quality
- M5 Stockouts
- M6 Supplier issues
- M10 Menu feedback
- M7 Maintenance
- M4 Staffing
- M13 Compliance/safety
- M0 Follow‑ups (required)

### Default C — Casual (single)
- M1 Trading snapshot
- M2 Service experience
- M4 Staffing
- M5 Stockouts
- M7 Maintenance
- M14 POS issues
- M12 External factors
- M0 Follow‑ups (required)

---

## 4) Notes for future (not required v0.1)
- Allow custom modules beyond the library (typed fields) (v0.2+).
- Trend spotting: weekly/monthly theme detection across all report content; outputs as “insight candidates” (not tasks).
- Expand tags and entity extraction for richer retrieval.

---

*End of document.*
