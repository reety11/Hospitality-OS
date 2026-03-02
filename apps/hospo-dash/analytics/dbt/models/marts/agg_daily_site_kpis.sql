{{
  config(
    materialized='table',
    partition_by={'field': 'business_date', 'data_type': 'date'},
    cluster_by=['site_id']
  )
}}

with sales as (
  select
    tenant_id,
    site_id,
    business_date,
    sum(gross_sales) as gross_sales,
    sum(net_sales) as net_sales,
    count(*) as total_checks
  from {{ ref('fact_sales') }}
  group by 1, 2, 3
),

reservations as (
  select
    tenant_id,
    site_id,
    date(scheduled_at) as business_date,
    sum(party_size) as booked_covers,
    sum(case when status = 'canceled' then party_size else 0 end) as cancellations,
    cast(null as int64) as no_shows
  from {{ ref('fact_reservation') }}
  group by 1, 2, 3
),

joined as (
  select
    coalesce(sales.tenant_id, reservations.tenant_id) as tenant_id,
    coalesce(sales.site_id, reservations.site_id) as site_id,
    coalesce(sales.business_date, reservations.business_date) as business_date,
    coalesce(sales.gross_sales, 0) as gross_sales,
    coalesce(sales.net_sales, 0) as net_sales,
    coalesce(sales.total_checks, 0) as total_checks,
    coalesce(reservations.booked_covers, 0) as booked_covers,
    coalesce(reservations.cancellations, 0) as cancellations,
    reservations.no_shows as no_shows
  from sales
  full outer join reservations
    on sales.tenant_id = reservations.tenant_id
    and sales.site_id = reservations.site_id
    and sales.business_date = reservations.business_date
)

select
  *,
  safe_divide(net_sales, nullif(total_checks, 0)) as avg_check_value
from joined

