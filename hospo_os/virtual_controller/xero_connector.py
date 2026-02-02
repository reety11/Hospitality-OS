from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Mapping, Sequence

from hospo_os.onboarding.backfill import CANONICAL_BQ_TABLES
from hospo_os.storage import BigQueryAdapter
from hospo_os.virtual_controller.bq import VIRTUAL_CONTROLLER_TABLES

DEFAULT_XERO_SOURCE_SYSTEM = "xero"


class XeroConnectorError(RuntimeError):
    pass


@dataclass(frozen=True)
class XeroBankBalanceSnapshot:
    account_id: str
    as_of: datetime
    balance_gbp: float
    currency: str
    source_record_id: str
    account_name: str | None = None
    balance_native: float | None = None
    raw_gcs_uri: str | None = None
    evidence_link: str | None = None
    source_system: str | None = None
    computed_at: datetime | None = None
    payload_json: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class XeroVatReportSnapshot:
    vat_period_id: str
    as_of: datetime
    net_vat_position_gbp: float
    evidence_link: str
    source_record_id: str
    snapshot_source: str | None = None
    payload_json: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class XeroLedgerSnapshot:
    record_id: str
    record_date: date
    payload_json: Mapping[str, Any] | None = None
    raw_gcs_uri: str | None = None
    captured_at: datetime | None = None
    site_id: str | None = None
    source_system: str | None = None


class XeroConnector:
    def list_bank_balance_snapshots(
        self,
        *,
        tenant_id: str,
        as_of: datetime | None = None,
    ) -> Sequence[XeroBankBalanceSnapshot]:
        raise NotImplementedError

    def get_vat_report_snapshot(
        self,
        *,
        tenant_id: str,
        vat_period_id: str,
        as_of: datetime | None = None,
    ) -> XeroVatReportSnapshot | None:
        raise NotImplementedError

    def list_ledger_snapshots(
        self,
        *,
        tenant_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Sequence[XeroLedgerSnapshot]:
        raise NotImplementedError


class InMemoryXeroConnector(XeroConnector):
    def __init__(
        self,
        *,
        bank_balances: Sequence[XeroBankBalanceSnapshot] | None = None,
        vat_snapshot: XeroVatReportSnapshot | None = None,
        ledger_snapshots: Sequence[XeroLedgerSnapshot] | None = None,
    ) -> None:
        self._bank_balances = tuple(bank_balances or ())
        self._vat_snapshot = vat_snapshot
        self._ledger_snapshots = tuple(ledger_snapshots or ())
        self._bank_balance_calls: list[tuple[str, datetime | None]] = []
        self._vat_calls: list[tuple[str, str, datetime | None]] = []
        self._ledger_calls: list[tuple[str, date | None, date | None]] = []

    def list_bank_balance_snapshots(
        self,
        *,
        tenant_id: str,
        as_of: datetime | None = None,
    ) -> Sequence[XeroBankBalanceSnapshot]:
        self._bank_balance_calls.append((tenant_id, as_of))
        return self._bank_balances

    def get_vat_report_snapshot(
        self,
        *,
        tenant_id: str,
        vat_period_id: str,
        as_of: datetime | None = None,
    ) -> XeroVatReportSnapshot | None:
        self._vat_calls.append((tenant_id, vat_period_id, as_of))
        return self._vat_snapshot

    def list_ledger_snapshots(
        self,
        *,
        tenant_id: str,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Sequence[XeroLedgerSnapshot]:
        self._ledger_calls.append((tenant_id, start_date, end_date))
        return self._ledger_snapshots

    def list_bank_balance_calls(self) -> list[tuple[str, datetime | None]]:
        return list(self._bank_balance_calls)

    def list_vat_calls(self) -> list[tuple[str, str, datetime | None]]:
        return list(self._vat_calls)

    def list_ledger_calls(self) -> list[tuple[str, date | None, date | None]]:
        return list(self._ledger_calls)


@dataclass(frozen=True)
class XeroBankBalanceIngestOutcome:
    status: str
    account_id: str
    as_of: datetime
    source_record_id: str


@dataclass(frozen=True)
class XeroVatSnapshotIngestOutcome:
    status: str
    vat_period_id: str
    as_of: datetime | None
    source_record_id: str | None


@dataclass(frozen=True)
class XeroLedgerSnapshotIngestOutcome:
    status: str
    record_id: str
    record_date: date


class XeroSnapshotIngestService:
    def __init__(self, *, bq: BigQueryAdapter, source_system: str | None = None) -> None:
        self._bq = bq
        self._source_system = (
            source_system or DEFAULT_XERO_SOURCE_SYSTEM
        ).strip() or DEFAULT_XERO_SOURCE_SYSTEM

    def ingest_bank_balance_snapshots(
        self,
        *,
        tenant_id: str,
        connector: XeroConnector,
        as_of: datetime | None = None,
    ) -> tuple[XeroBankBalanceIngestOutcome, ...]:
        cleaned_tenant = _clean_tenant_id(tenant_id)
        snapshots = connector.list_bank_balance_snapshots(tenant_id=cleaned_tenant, as_of=as_of)
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        now = datetime.now(timezone.utc)

        outcomes: list[XeroBankBalanceIngestOutcome] = []
        table = VIRTUAL_CONTROLLER_TABLES["bank_balance_snapshots"]
        for snapshot in snapshots:
            account_id = _clean_required(snapshot.account_id, "account_id")
            source_record_id = _clean_required(snapshot.source_record_id, "source_record_id")
            source_system = _clean_optional(snapshot.source_system) or self._source_system
            row = {
                "tenant_id": cleaned_tenant,
                "account_id": account_id,
                "account_name": snapshot.account_name,
                "currency": snapshot.currency,
                "as_of": snapshot.as_of,
                "balance_gbp": snapshot.balance_gbp,
                "balance_native": snapshot.balance_native,
                "source_system": source_system,
                "source_record_id": source_record_id,
                "raw_gcs_uri": snapshot.raw_gcs_uri,
                "evidence_link": snapshot.evidence_link,
                "computed_at": snapshot.computed_at or now,
            }
            self._bq.upsert(table, dataset, row)
            outcomes.append(
                XeroBankBalanceIngestOutcome(
                    status="upserted",
                    account_id=account_id,
                    as_of=snapshot.as_of,
                    source_record_id=source_record_id,
                )
            )

        return tuple(outcomes)

    def ingest_vat_snapshot(
        self,
        *,
        tenant_id: str,
        vat_period_id: str,
        connector: XeroConnector,
        as_of: datetime | None = None,
    ) -> XeroVatSnapshotIngestOutcome:
        cleaned_tenant = _clean_tenant_id(tenant_id)
        cleaned_period = _clean_required(vat_period_id, "vat_period_id")
        snapshot = connector.get_vat_report_snapshot(
            tenant_id=cleaned_tenant,
            vat_period_id=cleaned_period,
            as_of=as_of,
        )
        if snapshot is None:
            return XeroVatSnapshotIngestOutcome(
                status="skipped",
                vat_period_id=cleaned_period,
                as_of=None,
                source_record_id=None,
            )
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        source_record_id = _clean_required(snapshot.source_record_id, "source_record_id")
        snapshot_source = _clean_optional(snapshot.snapshot_source) or self._source_system

        row = {
            "tenant_id": cleaned_tenant,
            "vat_period_id": cleaned_period,
            "snapshot_source": snapshot_source,
            "as_of": snapshot.as_of,
            "net_vat_position_gbp": snapshot.net_vat_position_gbp,
            "evidence_link": snapshot.evidence_link,
            "source_record_id": source_record_id,
            "payload_json": snapshot.payload_json,
        }
        table = VIRTUAL_CONTROLLER_TABLES["vat_snapshots"]
        self._bq.upsert(table, dataset, row)

        return XeroVatSnapshotIngestOutcome(
            status="upserted",
            vat_period_id=cleaned_period,
            as_of=snapshot.as_of,
            source_record_id=source_record_id,
        )

    def ingest_ledger_snapshots(
        self,
        *,
        tenant_id: str,
        connector: XeroConnector,
        start_date: date | None = None,
        end_date: date | None = None,
        site_id: str | None = None,
        now: datetime | None = None,
    ) -> tuple[XeroLedgerSnapshotIngestOutcome, ...]:
        cleaned_tenant = _clean_tenant_id(tenant_id)
        snapshots = connector.list_ledger_snapshots(
            tenant_id=cleaned_tenant,
            start_date=start_date,
            end_date=end_date,
        )
        dataset = self._bq.dataset_for_tenant(cleaned_tenant)
        timestamp = now or datetime.now(timezone.utc)

        outcomes: list[XeroLedgerSnapshotIngestOutcome] = []
        table = CANONICAL_BQ_TABLES["ledger_snapshots"]
        for snapshot in snapshots:
            record_id = _clean_required(snapshot.record_id, "record_id")
            connector_name = _clean_optional(snapshot.source_system) or self._source_system
            row = {
                "tenant_id": cleaned_tenant,
                "site_id": _clean_optional(site_id) or _clean_optional(snapshot.site_id),
                "record_id": record_id,
                "record_date": snapshot.record_date,
                "connector_name": connector_name,
                "raw_gcs_uri": snapshot.raw_gcs_uri,
                "payload_json": snapshot.payload_json,
                "captured_at": snapshot.captured_at or timestamp,
            }
            self._bq.upsert(table, dataset, row)
            outcomes.append(
                XeroLedgerSnapshotIngestOutcome(
                    status="upserted",
                    record_id=record_id,
                    record_date=snapshot.record_date,
                )
            )

        return tuple(outcomes)


def _clean_tenant_id(tenant_id: str) -> str:
    cleaned = (tenant_id or "").strip()
    if not cleaned:
        raise XeroConnectorError("Missing tenant_id")
    return cleaned


def _clean_required(value: str, field_name: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise XeroConnectorError(f"Missing {field_name}")
    return cleaned


def _clean_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    return cleaned
