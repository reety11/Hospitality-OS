{{
  config(
    materialized='table',
    cluster_by=['tenant_id', 'site_id']
  )
}}

with reservations as (
  select
    tenant_id,
    site_id,
    reservation_id,
    booked_at,
    scheduled_at,
    party_size,
    status
  from {{ ref('stg_opentable_reservations') }}
)

select
  tenant_id,
  site_id,
  reservation_id,
  booked_at,
  scheduled_at,
  party_size,
  status
from reservations

