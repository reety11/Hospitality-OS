{{
  config(
    materialized='table',
    partition_by={'field': 'business_date', 'data_type': 'date'},
    cluster_by=['site_id']
  )
}}

with base as (
  select
    tenant_id,
    site_id,
    scheduled_at,
    party_size,
    status
  from {{ ref('fact_reservation') }}
),

bucketed as (
  select
    tenant_id,
    site_id,
    date(scheduled_at) as business_date,
    timestamp_seconds(div(unix_seconds(scheduled_at), 900) * 900) as bucket_start,
    sum(case when status != 'canceled' then party_size else 0 end) as booked_covers,
    cast(null as int64) as seated_covers
  from base
  group by 1, 2, 3, 4
)

select
  tenant_id,
  site_id,
  business_date,
  bucket_start,
  concat(tenant_id, ':', site_id, ':', cast(bucket_start as string)) as pacing_id,
  booked_covers,
  sum(booked_covers) over (
    partition by tenant_id, site_id, business_date
    order by bucket_start
    rows between unbounded preceding and current row
  ) as cumulative_booked_covers,
  seated_covers,
  cast(null as float64) as pacing_index
from bucketed
