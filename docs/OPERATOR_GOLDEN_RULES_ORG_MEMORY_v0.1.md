# Operator Golden Rules — Organisational Memory (org_memory) v0.1

These rules define **non-negotiable operator-facing behaviour** for Org Memory.

## 1) Evidence-first
- Answers must be grounded in retrieved tenant sources (SOPs, shift reports, tasks) and include citations/snippets.
- If there is insufficient evidence, say so and offer to create a knowledge gap candidate/task.

## 2) RBAC before retrieval
- Enforce site and role scoping before returning any chunk.
- Finance/HR sources are restricted and disabled by default.

## 3) Telegram DM-first
- Default is DM responses only; do not post detailed answers into busy group chats.
- Use inline buttons for fast next steps (show sources, create task, feedback).

## 4) No autonomous actions
- Org Memory never creates tasks silently.
- “Create task” produces a draft for Action Hub and requires DM confirmation by default.

## 5) Deterministic-first, LLM second
- Retrieval and filtering are deterministic.
- If LLM is enabled, it may only summarise retrieved passages under strict schema:
  - no new facts
  - no invented policies
  - no made-up numbers

## 6) Cost control is part of product quality
- Embeddings and answer generation are capped; hard-stop when caps are hit (default).
- When caps stop the flow, degrade gracefully: retrieval-only or “try again later”, and log cap-stop reason.

## 7) Store context for accountability
- Every query and answer is logged (who/when/site) with citations and model usage.
- Feedback (helpful/unhelpful) is logged and used to prioritise knowledge gaps.

