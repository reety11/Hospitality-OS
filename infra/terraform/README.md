# Hospo-OS Terraform Skeleton

This directory contains a validation-only Terraform skeleton for Hospo-OS Virtual Controller infrastructure.
It captures the intended resources (GCS buckets, per-tenant BigQuery datasets/tables, Pub/Sub topics, and
Cloud Run placeholders) without requiring apply during local development loops.

## Why this exists
- Aligns infra intent with VC-028 acceptance criteria and keeps the resource list explicit.
- Allows `terraform fmt` and `terraform validate` to run when Terraform is available.
- Avoids forcing Terraform into local loops by providing a skip-friendly validation script.

## Validation
From the repo root:

```bash
./scripts/validate_infra.sh
```

The script checks for Terraform and exits 0 with a note if it is not installed. When Terraform is
available, it runs `terraform fmt -check` and `terraform validate` inside this directory.
