from __future__ import annotations

from html import escape
from typing import Iterable, Mapping, Sequence

from hospo_os.virtual_controller.controller_packs import (
    PACK_TYPE_DAILY_FLASH,
    PACK_TYPE_MONTH_END,
    PACK_TYPE_WEEKLY,
    ControllerPackPayload,
)


def render_controller_pack_page(
    *,
    tenant_id: str,
    site_id: str | None,
    packs: Sequence[ControllerPackPayload],
    selected: ControllerPackPayload | None = None,
) -> str:
    pack_map = {pack.pack_type: pack for pack in packs}
    if selected:
        pack_map[selected.pack_type] = selected
    daily = pack_map.get(PACK_TYPE_DAILY_FLASH)
    weekly = pack_map.get(PACK_TYPE_WEEKLY)
    month_end = pack_map.get(PACK_TYPE_MONTH_END)

    return f"""<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Controller Packs - Hospo OS</title>
    <style>
      @import url("https://fonts.googleapis.com/css2?family=Fraunces:wght@500;600;700&family=Space+Grotesk:wght@400;500;600&display=swap");

      :root {{
        --ink: #14121a;
        --muted: #5b5a63;
        --bg: #f3efe7;
        --surface: #fffaf5;
        --accent: #c65b3e;
        --accent-2: #296d73;
        --accent-3: #d7b087;
        --line: #e3d8cc;
        --shadow: 0 26px 50px rgba(28, 24, 19, 0.15);
      }}

      * {{
        box-sizing: border-box;
      }}

      body {{
        margin: 0;
        font-family: "Space Grotesk", sans-serif;
        color: var(--ink);
        background: radial-gradient(circle at 20% 15%, #fff1e2 0%, var(--bg) 48%, #ece3d7 100%);
        min-height: 100vh;
      }}

      .glow {{
        position: fixed;
        top: -60px;
        right: -80px;
        width: 280px;
        height: 280px;
        border-radius: 50%;
        background: radial-gradient(circle, rgba(198, 91, 62, 0.32), transparent 70%);
        filter: blur(10px);
        z-index: 0;
      }}

      .glow.secondary {{
        top: auto;
        bottom: -140px;
        left: -80px;
        width: 360px;
        height: 360px;
        background: radial-gradient(circle, rgba(41, 109, 115, 0.3), transparent 70%);
      }}

      main {{
        position: relative;
        z-index: 1;
        max-width: 1180px;
        margin: 0 auto;
        padding: 40px 20px 80px;
      }}

      header {{
        display: grid;
        gap: 12px;
        margin-bottom: 28px;
      }}

      h1 {{
        margin: 0;
        font-family: "Fraunces", serif;
        font-size: clamp(32px, 4vw, 46px);
        letter-spacing: -0.6px;
      }}

      .subtitle {{
        margin: 0;
        color: var(--muted);
        font-size: 14px;
        max-width: 640px;
      }}

      .meta {{
        display: flex;
        flex-wrap: wrap;
        gap: 10px;
        font-size: 12px;
        color: var(--muted);
      }}

      .chip {{
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 6px 10px;
        border-radius: 999px;
        background: #fff4ea;
        border: 1px solid #f1dac8;
      }}

      .grid {{
        display: grid;
        gap: 18px;
      }}

      .grid.three {{
        grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      }}

      .card {{
        background: var(--surface);
        border-radius: 20px;
        padding: 20px;
        border: 1px solid var(--line);
        box-shadow: var(--shadow);
        display: grid;
        gap: 16px;
        min-height: 240px;
        animation: rise 0.7s ease both;
      }}

      .card h2 {{
        margin: 0;
        font-size: 18px;
        font-family: "Fraunces", serif;
      }}

      .card small {{
        color: var(--muted);
        font-size: 12px;
      }}

      .stats {{
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
        gap: 12px;
      }}

      .stat {{
        background: #fff;
        border-radius: 16px;
        padding: 12px;
        border: 1px solid var(--line);
      }}

      .stat h3 {{
        margin: 0;
        font-size: 18px;
      }}

      .stat p {{
        margin: 4px 0 0;
        font-size: 11px;
        color: var(--muted);
      }}

      .list {{
        display: grid;
        gap: 10px;
      }}

      .list-item {{
        padding: 10px 12px;
        border-radius: 14px;
        border: 1px solid var(--line);
        background: #fff;
        font-size: 12px;
        display: grid;
        gap: 4px;
      }}

      .list-item strong {{
        font-size: 13px;
      }}

      .pill {{
        display: inline-flex;
        align-items: center;
        gap: 4px;
        padding: 2px 8px;
        border-radius: 999px;
        font-size: 11px;
        background: #f4ebe0;
      }}

      .link {{
        color: var(--accent-2);
        text-decoration: none;
        font-weight: 600;
      }}

      .summary {{
        border-left: 3px solid var(--accent);
        padding-left: 12px;
        font-size: 12px;
        color: var(--muted);
      }}

      .empty {{
        color: var(--muted);
        font-size: 12px;
        padding: 10px 0;
      }}

      .recent {{
        margin-top: 26px;
        background: rgba(255, 255, 255, 0.7);
        border-radius: 18px;
        padding: 18px;
        border: 1px solid var(--line);
        display: grid;
        gap: 12px;
      }}

      .recent-grid {{
        display: grid;
        gap: 8px;
      }}

      @keyframes rise {{
        from {{
          opacity: 0;
          transform: translateY(20px);
        }}
        to {{
          opacity: 1;
          transform: translateY(0);
        }}
      }}
    </style>
  </head>
  <body>
    <div class="glow"></div>
    <div class="glow secondary"></div>
    <main>
      <header>
        <h1>Controller Packs</h1>
        <p class="subtitle">
          Evidence-backed finance snapshots across daily flash, weekly watchlists, and month-end
          rollups.
        </p>
        <div class="meta">
          <span class="chip">Tenant: {escape(tenant_id)}</span>
          <span class="chip">Site: {escape(site_id or "All sites")}</span>
        </div>
      </header>

      <section class="grid three">
        {_render_daily_pack(daily)}
        {_render_weekly_pack(weekly)}
        {_render_month_end_pack(month_end)}
      </section>

      {_render_recent(packs)}
    </main>
  </body>
</html>
"""


def _render_daily_pack(pack: ControllerPackPayload | None) -> str:
    if pack is None:
        return _render_empty_card("Daily Flash", "No daily flash pack stored yet.")
    sections = pack.sections
    invoices = sections.get("new_invoices", {})
    tasks = sections.get("open_tasks", {})
    alerts = sections.get("key_alerts", {})
    vat = sections.get("vat", {})
    return _render_card(
        title="Daily Flash",
        subtitle=f"Pack date: {pack.pack_date.isoformat()}",
        summary=pack.summary_text,
        stats=[
            ("New invoices", str(invoices.get("count", 0))),
            ("Open tasks", str(tasks.get("count", 0))),
            ("Key alerts", str(alerts.get("count", 0))),
            (
                "VAT due",
                vat.get("due_date") or "n/a",
            ),
        ],
        list_items=_format_invoice_list(invoices.get("invoices")),
        link=pack.dashboard_url,
    )


def _render_weekly_pack(pack: ControllerPackPayload | None) -> str:
    if pack is None:
        return _render_empty_card("Weekly Pack", "No weekly pack stored yet.")
    sections = pack.sections
    overhead = sections.get("overhead_watchlist", {})
    recurring = sections.get("recurring_charges", {})
    coverage = sections.get("invoice_coverage", {})
    ratio = coverage.get("coverage_ratio")
    ratio_text = f"{ratio:.0%}" if isinstance(ratio, (int, float)) else "n/a"
    return _render_card(
        title="Weekly Pack",
        subtitle=f"Week of {pack.pack_date.isoformat()}",
        summary=pack.summary_text,
        stats=[
            ("Overhead alerts", str(overhead.get("count", 0))),
            ("Recurring tasks", str(recurring.get("task_count", 0))),
            ("Coverage", ratio_text),
            ("Missing invoices", str(coverage.get("missing_count", 0))),
        ],
        list_items=_format_alert_list(overhead.get("alerts")),
        link=pack.dashboard_url,
    )


def _render_month_end_pack(pack: ControllerPackPayload | None) -> str:
    if pack is None:
        return _render_empty_card("Month-End Pack", "No month-end pack stored yet.")
    sections = pack.sections
    rollups = sections.get("rollups", {})
    anomalies = sections.get("biggest_anomalies", {})
    narrative = sections.get("narrative", {}).get("text")
    return _render_card(
        title="Month-End Pack",
        subtitle=pack.pack_date.strftime("%B %Y"),
        summary=narrative or pack.summary_text,
        stats=[
            ("Invoices", str(rollups.get("invoice_count", 0))),
            ("Net total", _format_gbp(rollups.get("net_total_gbp"))),
            ("VAT total", _format_gbp(rollups.get("vat_total_gbp"))),
            ("Anomalies", str(anomalies.get("count", 0))),
        ],
        list_items=_format_alert_list(anomalies.get("alerts")),
        link=pack.dashboard_url,
    )


def _render_card(
    *,
    title: str,
    subtitle: str,
    summary: str,
    stats: Sequence[tuple[str, str]],
    list_items: Iterable[str],
    link: str,
) -> str:
    stats_html = "".join(
        f'<div class="stat"><h3>{escape(value)}</h3><p>{escape(label)}</p></div>'
        for label, value in stats
    )
    items_html = "".join(f'<div class="list-item">{item}</div>' for item in list_items)
    items_html = items_html or '<div class="empty">No highlights yet.</div>'
    return f"""
<article class="card">
  <div>
    <h2>{escape(title)}</h2>
    <small>{escape(subtitle)}</small>
  </div>
  <div class="stats">{stats_html}</div>
  <div class="summary">{escape(summary)}</div>
  <div class="list">{items_html}</div>
  <a class="link" href="{escape(link)}">Open pack</a>
</article>
"""


def _render_empty_card(title: str, message: str) -> str:
    return f"""
<article class="card">
  <div>
    <h2>{escape(title)}</h2>
    <small>Awaiting next run</small>
  </div>
  <div class="empty">{escape(message)}</div>
</article>
"""


def _render_recent(packs: Sequence[ControllerPackPayload]) -> str:
    if not packs:
        return ""
    rows = []
    for pack in packs[:6]:
        rows.append(
            f'<div class="list-item"><strong>{escape(pack.pack_type)}</strong>'
            f"<span>{escape(pack.pack_date.isoformat())}</span>"
            f'<span class="pill">{escape(pack.site_id or "All sites")}</span>'
            f'<a class="link" href="{escape(pack.dashboard_url)}">View</a>'
            "</div>"
        )
    return f"""
<section class="recent">
  <h2>Recent packs</h2>
  <div class="recent-grid">
    {''.join(rows)}
  </div>
</section>
"""


def _format_invoice_list(items: object) -> list[str]:
    invoices = _coerce_list(items)
    lines = []
    for invoice in invoices:
        supplier = escape(str(invoice.get("supplier_key") or "Supplier"))
        number = escape(str(invoice.get("invoice_number") or ""))
        amount = _format_gbp(invoice.get("gross_total_gbp"))
        lines.append(f"<strong>{supplier}</strong> {number}<span>{amount}</span>")
    return lines


def _format_alert_list(items: object) -> list[str]:
    alerts = _coerce_list(items)
    lines = []
    for alert in alerts:
        title = escape(str(alert.get("title") or "Alert"))
        severity = escape(str(alert.get("severity") or ""))
        summary = escape(str(alert.get("summary") or ""))
        lines.append(
            f'<strong>{title}</strong> <span class="pill">{severity}</span>'
            f"<span>{summary}</span>"
        )
    return lines


def _coerce_list(value: object) -> list[Mapping[str, object]]:
    if value is None:
        return []
    if isinstance(value, list):
        return [item if isinstance(item, Mapping) else {"value": item} for item in value]
    return []


def _format_gbp(value: object) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "n/a"
    return f"£{number:,.2f}"
