{{
  config(
    materialized='table'
  )
}}

with invoices as (
  select *
  from {{ ref('stg_xero_invoices') }}
),

base as (
  select
    tenant_id,
    -- If we don't have site mappings yet, allow this to be null.
    nullif(site_id, '') as site_id,
    invoice_id,
    contact_name,
    total,
    due_date,
    status
  from invoices
)

select *
from base

