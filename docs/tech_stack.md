# Hospo-OS Tech Stack Decisions (Google-first)

This is a *practical*, production-leaning stack aligned to the Tech Stack notes.

## Core data
- **BigQuery**: canonical structured warehouse + feature marts
- **GCS**: raw zone (API payloads, CSVs, PDFs) + archive
- **Vertex AI Gemini**: reasoning, summarisation, prioritisation, structured extraction
- **Gemini File Search**: retrieval over unstructured docs (contracts, SOPs, invoices for discovery)

## Compute + orchestration
- **Cloud Run**: containerised connector services + agent runners
- **Pub/Sub**: event bus (reservation changes, POS close, invoice uploaded, approval events)
- **Cloud Workflows**: orchestrate multi-step agent runs with retries/timeouts
- **Cloud Scheduler**: daily/weekly/monthly runs

## Secrets + security
- **Secret Manager**: API keys, OAuth client secrets, encryption keys refs
- **IAM service accounts** per environment and (optionally) per tenant
- **Cloud KMS** for encrypting sensitive fields / signed URLs / per-tenant keys (recommended)

## Tenancy isolation (decision required)
Option A (recommended early): **dataset per tenant (restaurant group)**  
- Pros: strong isolation, easy deletion/export, simpler GDPR boundaries  
- Cons: more datasets/tables to manage

Option B: **single dataset with tenant_id partitioning + row-level security**  
- Pros: simpler schema deployment, easier cross-tenant benchmarking  
- Cons: higher blast radius, harder deletion hygiene

## Observability + cost control
- Cloud Logging + Monitoring
- Token + runtime metering per tenant and per agent
- Deterministic compute in BQ; Gemini only for “meaningful events” + narratives


---

## Addendum (2026-01-12) — Tenancy isolation decision closed

Per decision **D-006**, Hospo‑OS uses **BigQuery dataset-per-tenant** as the accepted v1 tenancy model.

Option B (single dataset with tenant_id partitioning) remains a possible future evolution for anonymised benchmarking, but is not the v1 default.

## Addendum (2026-01-13) — BigQuery MCP usage

Per decision **D-035**, BigQuery MCP tooling may be used for **development/diagnostics** but is **not** a production dependency for Hospo‑OS agents.
Production agents must use controlled, parameterised BigQuery jobs/queries and must not rely on ad hoc LLM-driven querying.
