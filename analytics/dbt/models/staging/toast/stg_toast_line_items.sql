{{
  config(
    materialized='incremental',
    unique_key='line_item_id',
    incremental_strategy='insert_overwrite',
    partition_by={'field': 'business_date', 'data_type': 'date'},
    cluster_by=['tenant_id', 'site_id', 'check_id']
  )
}}

with source as (
  select *
  from {{ source('raw', 'toast_line_items') }}
),

typed as (
  select
    cast(tenant_id as string) as tenant_id,
    cast(site_id as string) as site_id,
    cast(check_id as string) as check_id,
    cast(line_item_id as string) as line_item_id,
    cast(menu_item_name as string) as menu_item_name,
    cast(qty as numeric) as qty,
    cast(price as numeric) as price,
    cast(opened_at as timestamp) as opened_at,
    cast(closed_at as timestamp) as closed_at,
    date(cast(closed_at as timestamp)) as business_date
  from source
  where line_item_id is not null
    and check_id is not null

  {% if is_incremental() %}
    and date(cast(closed_at as timestamp)) >= date_sub(current_date(), interval 7 day)
  {% endif %}
)

select *
from typed

