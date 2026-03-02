# 12 — Cost Model (Phase 1, GCP)

This section is deliberately written in plain English.

---

## 1) What actually costs money in this system?

1. **Compute** (Cloud Run / Cloud Run Jobs)
2. **Warehouse** (BigQuery storage + queries)
3. **Storage** (GCS raw JSON)
4. **Networking + logging** (can be non-trivial if you log too much)
5. **Third-party services** (Auth, Sentry, invoice scanning, etc.)

Key point:
- With BigQuery + Cloud Run, there is **no “always-on server bill”** by default. Things scale down when idle.

---

## 2) Why the warehouse can be cheap for restaurant dashboards

Restaurants do not generate “big data” by modern standards.

Even busy restaurants:
- orders per day: hundreds to low thousands
- line items per day: a few thousand to tens of thousands

If we:
- partition tables by date, and
- only refresh today’s partition every 15 minutes,
then each query is scanning a tiny slice of data.

**The expensive way**:
- query raw order lines for every dashboard view
- do heavy joins on the fly

**The cheap way (our design)**:
- precompute `agg_sales_daily`, `agg_sales_intraday_15m`, `agg_top_items_period`
- dashboards read small tables

---

## 3) Data freshness and cost (your specific requirements)

You said:
- only sales + booked covers need to be “fresh-ish”
- everything else can be nightly

This reduces cost because:
- fewer API calls
- fewer transforms
- fewer BigQuery queries
- less chance of “always-on” compute

**Decision baked into this architecture:**
- intraday updates only touch today’s partitions
- nightly job handles last 7 days backfill (small)

---

## 4) Rough cost expectations (1–10 clients)

These are order-of-magnitude, not a quote.

For 1–10 sites, typical monthly GCP spend for this architecture is often:
- **BigQuery storage**: effectively negligible (single-digit £)
- **BigQuery queries**: low (tens of £) if using aggregates
- **Cloud Run**: low (tens of £) unless traffic is heavy
- **Logging**: can become the surprise cost if logs are too verbose

A realistic early-stage range (careful engineering):
- **£50–£300/month total platform cost** for a handful of sites
- not £50–£300 per site

The biggest hidden cost is not GCP — it’s engineering time, support, and vendor integration maintenance.

---

## 5) Why Tenzo can charge £150–£200/site and survive

At that price point, if you have 30 sites you have:
- £4,500–£6,000/month revenue

You should not be losing money on cloud costs alone.

If you were, it would mean you’re doing one of these:
- running an always-on expensive warehouse compute cluster
- querying raw detail tables constantly
- not partitioning/clustering
- returning huge datasets to the frontend
- logging massive payloads

Our design avoids those failure modes.

---

## 6) Optional add-on cost: invoice scanning

Invoice scanning via Document AI or similar is priced per page.
That can be a significant cost *if* customers scan lots of invoices.

This is why it should be:
- a separate tier
- pass-through cost + margin
- with clear per-page pricing

---

## 7) Practical cost controls (must implement)

- Pre-aggregate for dashboards (already required)
- Limit dashboard time range queries (max 365 days in phase 1)
- Cache responses for “today” endpoints (60–120s)
- Keep RAW retention at 13 months (not forever)
- Log metadata, not full payloads
- Use bytes-scanned monitoring dashboards in BigQuery

