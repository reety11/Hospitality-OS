{{
  config(
    materialized='incremental',
    unique_key='sale_id',
    incremental_strategy='insert_overwrite',
    partition_by={'field': 'business_date', 'data_type': 'date'},
    cluster_by=['tenant_id', 'site_id']
  )
}}

with base as (
  select
    tenant_id,
    site_id,
    business_date,
    check_id as sale_id,
    opened_at,
    closed_at,
    gross_sales,
    net_sales,
    tax,
    tip,
    service_charge
  from {{ ref('stg_toast_checks') }}

  {% if is_incremental() %}
    where business_date >= date_sub(current_date(), interval 7 day)
  {% endif %}
)

select *
from base

