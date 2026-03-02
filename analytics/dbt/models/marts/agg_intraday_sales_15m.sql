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
    business_date,
    datetime_trunc(closed_at, minute, 15) as bucket_start,
    net_sales
  from {{ ref('fact_sales') }}
  where business_date = current_date()
),

bucketed as (
  select
    tenant_id,
    site_id,
    business_date,
    bucket_start,
    sum(net_sales) as net_sales,
    count(*) as checks_count
  from base
  group by 1, 2, 3, 4
)

select
  tenant_id,
  site_id,
  business_date,
  bucket_start,
  net_sales,
  checks_count,
  sum(net_sales) over (
    partition by tenant_id, site_id, business_date
    order by bucket_start
  ) as cumulative_net_sales
from bucketed

