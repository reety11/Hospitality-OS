{{
  config(
    materialized='incremental',
    unique_key='sale_item_id',
    incremental_strategy='insert_overwrite',
    partition_by={'field': 'business_date', 'data_type': 'date'},
    cluster_by=['tenant_id', 'site_id', 'sale_id']
  )
}}

with base as (
  select
    tenant_id,
    site_id,
    business_date,
    check_id as sale_id,
    line_item_id as sale_item_id,
    menu_item_name,
    qty,
    price,
    opened_at,
    closed_at
  from {{ ref('stg_toast_line_items') }}

  {% if is_incremental() %}
    where business_date >= date_sub(current_date(), interval 7 day)
  {% endif %}
)

select *
from base

