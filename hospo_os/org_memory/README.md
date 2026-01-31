# Org Memory (Telegram-first v0.1)

## Mission
- Deliver evidence-only Q&A over an operator's approved knowledge base with clear citations.
- Keep responses grounded in retrieved sources, with explicit "no evidence" outcomes when nothing is found.

## Scope (v0.1)
- Ingest approved documents and operational sources into a searchable memory index.
- Support Telegram DM queries that return cited answers or a "no evidence" response.
- Hand off knowledge gaps to Action Hub when the operator requests follow-up.

## Non-goals
- Not a general internet chatbot.
- Not a document management system (DMS) or long-term file repository.
- Not an autonomous decision-maker; operators stay in control of actions.

## Why + validation
Org Memory exists to reduce time spent hunting for SOPs and past decisions while preserving operator trust.
Validate baseline scaffolding and guardrails with `./scripts/validate.sh` (lint + unit tests).
