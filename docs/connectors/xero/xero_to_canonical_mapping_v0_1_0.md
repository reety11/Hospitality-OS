# Xero → Hospo‑OS Field-Level Mapping (v0.1.0)
This document is **the mapping law** for the v0.1 Xero connector. Do not invent mappings.

## Summary decision
v0.1 uses **Path B**: populate `xero_bills` and `xero_bill_lines` (plus raw indexes + snapshots).  
Mapping into `invoice_headers/invoice_lines` is deferred unless your main repo explicitly requires those tables.

## Bills (ACCPAY) mapping
Source: Xero Accounting API `Invoices` endpoint filtered to `Type=ACCPAY`.

### Target: xero_bills
- tenant_id: Hospo tenant id
- xero_bill_id: InvoiceID
- site_id: mapped from tracking category option (if configured)
- updated_at: UpdatedDateUTC (UTC timestamp)
- status: Status
- bill_date: Date
- due_date: DueDate (nullable)
- contact_id: Contact.ContactID
- contact_name: Contact.Name
- currency: CurrencyCode
- total: Total
- amount_due: AmountDue
- raw_gcs_uri: URI of raw batch containing this invoice (immutable evidence)
- source_system: "xero"
- source_record_id: InvoiceID

### Target: xero_bill_lines
For each LineItem in Invoices[].LineItems:
- line_id: deterministic hash of (InvoiceID + line_index + (Description|LineAmount))
- site_id: mapped from tracking category option (if configured)
- description: Description
- quantity: Quantity
- unit_amount: UnitAmount
- account_code: AccountCode
- tax_type: TaxType
- line_amount: LineAmount
- raw_gcs_uri: same as parent
- source_record_id: InvoiceID + ":" + line_id

## Bank balances
Source: Bank Summary report (allowlisted Reports API).
- Populate `bank_balance_snapshots` with as_of timestamp from report run.
- Store raw report JSON in GCS and index in raw_xero_ledger_snapshots_index.

## VAT
Default: if VAT cannot be derived deterministically from allowlisted reports, set connector capability `vat_supported=false` and do not populate vat tables (no fabrication).

## FX
Default: do not convert non‑GBP unless deterministic FX configured. Store native values and leave GBP fields null or set via configured conversion.

## Site mapping (optional)
If tenant provides mapping from Xero tracking category option → site_id, apply it; otherwise leave site_id null (tenant-level finance).
