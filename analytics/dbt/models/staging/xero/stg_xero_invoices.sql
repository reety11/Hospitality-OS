{{
  config(
    materialized='view'
  )
}}

with source as (
  select *
  from {{ source('raw', 'xero_invoices') }}
),

base as (
  select
    cast(tenant_id as string) as tenant_id,
    cast(site_id as string) as site_id,
    cast(invoice_id as string) as invoice_id,
    cast(type as string) as invoice_type,
    cast(status as string) as status,
    cast(contact_name as string) as contact_name,
    cast(invoice_number as string) as invoice_number,
    cast(date as date) as invoice_date,
    cast(due_date as date) as due_date,
    cast(currency_code as string) as currency_code,
    cast(total as numeric) as total,
    cast(total_tax as numeric) as total_tax,
    cast(amount_due as numeric) as amount_due,
    cast(amount_paid as numeric) as amount_paid,
    cast(updated_date_utc as timestamp) as updated_at
  from source
  where invoice_id is not null
)

select *
from base

