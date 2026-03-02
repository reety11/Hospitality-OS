{{
  config(
    materialized='incremental',
    unique_key='check_id',
    incremental_strategy='insert_overwrite',
    partition_by={'field': 'business_date', 'data_type': 'date'},
    cluster_by=['tenant_id', 'site_id']
  )
}}

with source as (
  select *
  from {{ source('raw', 'toast_checks') }}
),

typed as (
  select
    cast(tenant_id as string) as tenant_id,
    cast(site_id as string) as site_id,
    cast(check_id as string) as check_id,
    cast(opened_at as timestamp) as opened_at,
    cast(closed_at as timestamp) as closed_at,
    date(cast(closed_at as timestamp)) as business_date,
    cast(gross_sales as numeric) as gross_sales,
    cast(net_sales as numeric) as net_sales,
    cast(tax as numeric) as tax,
    cast(tip as numeric) as tip,
    cast(service_charge as numeric) as service_charge
  from source
  where check_id is not null

  {% if is_incremental() %}
    and date(cast(closed_at as timestamp)) >= date_sub(current_date(), interval 7 day)
  {% endif %}
)

select *
from typed

