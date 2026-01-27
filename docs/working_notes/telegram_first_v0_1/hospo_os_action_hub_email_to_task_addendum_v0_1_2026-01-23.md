# Action Hub — Email-to-Task Intake (v0.1) Addendum (2026-01-23)

This addendum defines how **email forwarding** creates work in Action Hub, aligned to your preference:

- **Instruction is provided in the first line of the forwarded email**
- Email forwarding is treated as **high intent**, similar to **tagging the bot in Telegram**
- LLM is used to draft a structured task card, then a human confirms

---

## 1) User experience (plain English)

### 1.1 How a manager creates a task from email
1) Manager forwards an email to the Hospo‑OS capture inbox (tenant/site-specific).
2) Manager writes a **single instruction line at the top** of the email body, e.g.:
   - “Please chase credit note and confirm by Friday.”
   - “Book engineer for Monday morning.”
   - “FYI only — no action.”

3) Hospo‑OS sends the manager a **Telegram DM** with a draft task card:
   - Title (draft)
   - Summary (draft)
   - Category (suggested)
   - Suggested owner/role (if clear)
   - Suggested due date (only if explicit)
   - Attachments indicator (📎)

Buttons:
- **Create task**
- **Edit**
- **Cancel**
- **View attachments**

4) When the manager taps **Create task**, the task is created and assigned, and the assignee receives a DM.

---

## 2) System behaviour (deterministic + LLM, strict)

### 2.1 Email parsing (deterministic)
On inbound email:
- Identify the **forwarder** (the authenticated sender email address).
- Resolve **tenant/site** based on the capture inbox alias (preferred), otherwise from forwarder mapping.
- Extract metadata:
  - subject
  - original sender (if available)
  - received_at
  - attachment filenames/types

### 2.2 Instruction line extraction (deterministic)
- Take the **first non-empty line** of the email body that appears *before* the forwarded/quoted content.
- Heuristics to ignore forwarded headers (e.g., lines starting with “---------- Forwarded message ----------”, “From:”, “Sent:”, “To:”, “Subject:”).
- That extracted line becomes `instruction_text`.

### 2.3 LLM drafting (bounded + evidence-based)
LLM input is strictly bounded to control cost:
- instruction_text
- email subject
- a clipped excerpt of the email body (e.g., first N characters after the forwarded header)
- attachment filenames
- site context (site name)

LLM output schema: **TaskDraft**
- title_draft
- description_draft (short)
- category_suggested (from controlled taxonomy)
- owner_suggested (role/person only if clearly implied)
- due_at_suggested (only if explicit in instruction_text or email excerpt)
- evidence_quotes[] (must include the instruction_text verbatim as the primary evidence)
- confidence scores

### 2.4 Confirmation requirement (v0.1 default)
- Email forwarding creates a **TaskCandidate in “awaiting_confirmation” status** owned by the forwarder.
- It does **not** become an actual task until the forwarder taps **Create task** in Telegram.
- This prevents erroneous tasks and keeps provider out of triage.

### 2.5 “FYI / No action” handling
If instruction_text clearly indicates no action (e.g., “FYI only”, “no action”):
- candidate is marked dismissed (with audit), or stored as FYI note (optional), but no task is created.

---

## 3) What if the forwarder forgets to write the first-line instruction?

Default v0.1 behaviour:
- Hospo‑OS sends a Telegram DM to the forwarder:
  - “Email received but no instruction line found. Reply with what to do.”
Buttons:
- “Create as FYI (no task)”
- “Write instruction now” (opens a reply prompt)

This avoids paying for a useless LLM call and avoids guessing intent.

---

## 4) Attachments (important)

- All email attachments are stored in canonical object storage under tenant/site.
- The task draft card shows an attachment indicator and allows “View attachments” (via link or via Telegram file send, depending on policy).
- If a task is created, attachments become task evidence refs automatically.

---

## 5) Cost control (still compatible with “LLM handles emails”)

- LLM runs only when a valid instruction_text is present (or when the forwarder requests a summary in triage).
- LLM context is clipped to prevent long email threads from exploding tokens.
- Tenant-level budget config can cap “LLM email parses per month”; when exceeded:
  - fallback = create candidate with deterministic metadata only and ask user to type a short summary.

---

## 6) Packaging recommendation (v0.1)

- Email-to-task should be **native** v0.1 functionality.
- Cost protection should be via **fair-use LLM budget**, not a separate paid add-on by default.

---

*End of addendum.*
