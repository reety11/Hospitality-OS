{{
  config(
    materialized='incremental',
    unique_key='reservation_id',
    incremental_strategy='insert_overwrite',
    partition_by={'field': 'scheduled_date', 'data_type': 'date'},
    cluster_by=['tenant_id', 'site_id']
  )
}}

with source as (
  select *
  from {{ source('raw', 'opentable_reservations') }}
),

typed as (
  select
    cast(tenant_id as string) as tenant_id,
    cast(site_id as string) as site_id,
    cast(reservation_id as string) as reservation_id,
    cast(status as string) as status,
    cast(party_size as int64) as party_size,
    cast(booked_at as timestamp) as booked_at,
    cast(scheduled_at as timestamp) as scheduled_at,
    date(cast(scheduled_at as timestamp)) as scheduled_date,
    cast(canceled_at as timestamp) as canceled_at,
    cast(seated_at as timestamp) as seated_at
  from source
  where reservation_id is not null

  {% if is_incremental() %}
    and date(cast(scheduled_at as timestamp)) >= date_sub(current_date(), interval 7 day)
  {% endif %}
)

select *
from typed

