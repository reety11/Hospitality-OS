"""Create integrations and sync runs.

Revision ID: 0002_integrations_and_sync_runs
Revises: 0001_core_tenant_entities
Create Date: 2026-02-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "0002_integrations_and_sync_runs"
down_revision = "0001_core_tenant_entities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    integration_provider = postgresql.ENUM(
        "toast",
        "opentable",
        "xero",
        name="integration_provider",
    )
    integration_provider.create(op.get_bind(), checkfirst=True)

    sync_run_status = postgresql.ENUM(
        "running",
        "success",
        "failed",
        name="sync_run_status",
    )
    sync_run_status.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "integrations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("site_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider", integration_provider, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["site_id"], ["sites.id"]),
    )
    op.create_index("ix_integrations_site_id", "integrations", ["site_id"], unique=False)

    op.create_table(
        "integration_accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("integration_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("external_account_id", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["integration_id"], ["integrations.id"]),
    )
    op.create_index(
        "ix_integration_accounts_integration_id",
        "integration_accounts",
        ["integration_id"],
        unique=False,
    )

    op.create_table(
        "sync_runs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("integration_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sync_run_status, nullable=False),
        sa.Column("error_summary", sa.String(length=1024), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["integration_id"], ["integrations.id"]),
    )
    op.create_index("ix_sync_runs_integration_id", "sync_runs", ["integration_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_sync_runs_integration_id", table_name="sync_runs")
    op.drop_table("sync_runs")

    op.drop_index(
        "ix_integration_accounts_integration_id", table_name="integration_accounts"
    )
    op.drop_table("integration_accounts")

    op.drop_index("ix_integrations_site_id", table_name="integrations")
    op.drop_table("integrations")

    sync_run_status = postgresql.ENUM(
        "running",
        "success",
        "failed",
        name="sync_run_status",
    )
    sync_run_status.drop(op.get_bind(), checkfirst=True)

    integration_provider = postgresql.ENUM(
        "toast",
        "opentable",
        "xero",
        name="integration_provider",
    )
    integration_provider.drop(op.get_bind(), checkfirst=True)

