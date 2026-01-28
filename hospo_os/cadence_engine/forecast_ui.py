from __future__ import annotations


def render_forecast_page() -> str:
    return """<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Weekly Forecast - Hospo OS</title>
    <style>
      @import url("https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,700&family=Space+Grotesk:wght@400;500;600;700&display=swap");

      :root {
        --ink: #1b1f24;
        --muted: #5f6b7a;
        --bg: #f4f0e8;
        --panel: #fff8ef;
        --accent: #d65d2b;
        --accent-dark: #a74520;
        --accent-soft: #f5d3c3;
        --line: #e2d6c6;
        --shadow: 0 20px 50px rgba(18, 15, 10, 0.15);
      }

      * {
        box-sizing: border-box;
      }

      body {
        margin: 0;
        font-family: "Space Grotesk", sans-serif;
        background: radial-gradient(circle at top left, #fff3e2 0%, var(--bg) 55%, #efe6da 100%);
        color: var(--ink);
        min-height: 100vh;
      }

      header {
        padding: 32px 20px 16px;
      }

      .title {
        font-family: "Fraunces", serif;
        font-size: 32px;
        letter-spacing: -0.5px;
        margin: 0 0 6px;
      }

      .subtitle {
        margin: 0;
        color: var(--muted);
        font-size: 14px;
      }

      .container {
        padding: 0 20px 32px;
        max-width: 920px;
        margin: 0 auto;
      }

      .summary {
        display: grid;
        gap: 14px;
        margin-bottom: 20px;
      }

      .pill {
        display: inline-flex;
        align-items: center;
        gap: 8px;
        padding: 10px 14px;
        border-radius: 999px;
        background: var(--panel);
        border: 1px solid var(--line);
        font-size: 13px;
      }

      .confidence {
        font-weight: 600;
        color: var(--accent-dark);
      }

      .banner {
        padding: 14px 16px;
        border-radius: 12px;
        border: 1px solid var(--accent-soft);
        background: #fff1ea;
        color: #8a3a1e;
        font-size: 13px;
      }

      .grid {
        display: grid;
        gap: 16px;
      }

      .row-card {
        background: var(--panel);
        border: 1px solid var(--line);
        border-radius: 18px;
        padding: 16px;
        box-shadow: var(--shadow);
        animation: rise 0.6s ease both;
      }

      .row-header {
        display: flex;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
        margin-bottom: 14px;
      }

      .row-title {
        font-size: 18px;
        font-weight: 600;
      }

      .row-subtitle {
        font-size: 12px;
        color: var(--muted);
      }

      .badge {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 6px 10px;
        border-radius: 999px;
        background: #fff;
        border: 1px solid var(--line);
        font-size: 12px;
        color: var(--muted);
      }

      .inputs {
        display: grid;
        gap: 12px;
      }

      .input-group {
        display: grid;
        gap: 6px;
      }

      label {
        font-size: 12px;
        color: var(--muted);
      }

      input {
        padding: 10px 12px;
        border-radius: 10px;
        border: 1px solid var(--line);
        font-size: 14px;
        font-family: inherit;
      }

      input[readonly] {
        background: #f7efe4;
        color: var(--muted);
      }

      .actions {
        display: flex;
        flex-wrap: wrap;
        gap: 10px;
        margin-top: 12px;
      }

      button {
        border: none;
        padding: 10px 16px;
        border-radius: 999px;
        font-family: inherit;
        font-size: 13px;
        cursor: pointer;
        transition: transform 0.2s ease, box-shadow 0.2s ease;
      }

      button.primary {
        background: var(--accent);
        color: #fff;
        box-shadow: 0 8px 16px rgba(214, 93, 43, 0.25);
      }

      button.secondary {
        background: #fff;
        color: var(--accent-dark);
        border: 1px solid var(--accent-soft);
      }

      button:disabled {
        opacity: 0.6;
        cursor: not-allowed;
        transform: none;
      }

      .context {
        margin-top: 12px;
        padding-top: 12px;
        border-top: 1px dashed var(--line);
        font-size: 12px;
        color: var(--muted);
        display: grid;
        gap: 8px;
      }

      .context strong {
        color: var(--ink);
      }

      .context-list {
        display: grid;
        gap: 6px;
      }

      .footer {
        margin-top: 24px;
        display: grid;
        gap: 12px;
      }

      .status {
        font-size: 13px;
        color: var(--muted);
      }

      @keyframes rise {
        from {
          opacity: 0;
          transform: translateY(12px);
        }
        to {
          opacity: 1;
          transform: translateY(0);
        }
      }

      @media (min-width: 720px) {
        .inputs {
          grid-template-columns: repeat(3, minmax(0, 1fr));
        }
        .summary {
          grid-template-columns: repeat(3, minmax(0, 1fr));
        }
      }
    </style>
  </head>
  <body>
    <header class="container">
      <p class="subtitle" id="breadcrumb">Cadence Engine</p>
      <h1 class="title">Weekly Forecast</h1>
      <p class="subtitle" id="week-label">Loading week...</p>
    </header>

    <main class="container">
      <section class="summary">
        <div class="pill">Driver: <span id="driver-mode">-</span></div>
        <div class="pill">Approval: <span id="approval-mode">-</span></div>
        <div class="pill">Confidence: <span class="confidence" id="confidence-score">-</span></div>
      </section>
      <div class="banner" id="confidence-banner" style="display: none;">
        Confidence is low based on available history. Double-check assumptions before submitting.
      </div>

      <div class="actions">
        <button class="secondary" id="apply-all">Apply suggestions</button>
        <button class="primary" id="submit-forecast">Submit forecast</button>
      </div>

      <section class="grid" id="forecast-grid"></section>

      <div class="footer">
        <div class="status" id="status-line">Ready.</div>
      </div>
    </main>

    <script>
      const state = {
        rows: [],
        submissionKey: null,
        weekStartDate: null,
      };

      const params = new URLSearchParams(window.location.search);
      const tenantId = params.get("tenant_id") || "tenant-1";
      const siteId = params.get("site_id") || "site-1";
      const weekStart = params.get("week_start");

      const grid = document.getElementById("forecast-grid");
      const weekLabel = document.getElementById("week-label");
      const confidenceBanner = document.getElementById("confidence-banner");
      const driverMode = document.getElementById("driver-mode");
      const approvalMode = document.getElementById("approval-mode");
      const confidenceScore = document.getElementById("confidence-score");
      const statusLine = document.getElementById("status-line");

      function formatCurrency(value) {
        if (value === null || value === undefined || Number.isNaN(value)) return "-";
        return "GBP " + Number(value).toFixed(2);
      }

      function formatConfidence(value) {
        if (value === null || value === undefined) return "-";
        return Math.round(value * 100) + "%";
      }

      function buildRow(row, index) {
        const card = document.createElement("div");
        card.className = "row-card";
        card.style.animationDelay = `${index * 40}ms`;

        const header = document.createElement("div");
        header.className = "row-header";

        const titleWrap = document.createElement("div");
        titleWrap.innerHTML = `<div class="row-title">${row.day_label} - ${row.service_name}</div>
          <div class="row-subtitle">${row.service_date}</div>`;

        const badge = document.createElement("div");
        badge.className = "badge";
        badge.textContent = `Confidence ${formatConfidence(row.suggestion.confidence)}`;

        header.appendChild(titleWrap);
        header.appendChild(badge);

        const inputs = document.createElement("div");
        inputs.className = "inputs";

        const coversInput = document.createElement("input");
        coversInput.type = "number";
        coversInput.min = "0";
        coversInput.value = row.suggestion.covers ?? 0;

        const sphInput = document.createElement("input");
        sphInput.type = "number";
        sphInput.min = "0";
        sphInput.step = "0.1";
        sphInput.value = row.suggestion.sph ?? 0;

        const salesInput = document.createElement("input");
        salesInput.type = "text";
        salesInput.readOnly = true;

        const coversGroup = document.createElement("div");
        coversGroup.className = "input-group";
        coversGroup.appendChild(labelFor("Covers"));
        coversGroup.appendChild(coversInput);

        const sphGroup = document.createElement("div");
        sphGroup.className = "input-group";
        sphGroup.appendChild(labelFor("SPH"));
        sphGroup.appendChild(sphInput);

        const salesGroup = document.createElement("div");
        salesGroup.className = "input-group";
        salesGroup.appendChild(labelFor("Sales (derived)"));
        salesGroup.appendChild(salesInput);

        inputs.appendChild(coversGroup);
        inputs.appendChild(sphGroup);
        inputs.appendChild(salesGroup);

        const actions = document.createElement("div");
        actions.className = "actions";

        const applyButton = document.createElement("button");
        applyButton.className = "secondary";
        applyButton.textContent = "Apply suggestion";
        function applySuggestion() {
          coversInput.value = row.suggestion.covers ?? 0;
          sphInput.value = row.suggestion.sph ?? 0;
          updateSales();
        }

        applyButton.addEventListener("click", applySuggestion);

        actions.appendChild(applyButton);

        function updateSales() {
          const covers = Number(coversInput.value) || 0;
          const sph = Number(sphInput.value) || 0;
          salesInput.value = formatCurrency(covers * sph);
        }

        coversInput.addEventListener("input", updateSales);
        sphInput.addEventListener("input", updateSales);
        updateSales();

        const context = document.createElement("div");
        context.className = "context";
        context.appendChild(buildContext(row));

        card.appendChild(header);
        card.appendChild(inputs);
        card.appendChild(actions);
        card.appendChild(context);

        return {
          card,
          applySuggestion,
          getPayload() {
            const covers = Number(coversInput.value) || 0;
            const sph = Number(sphInput.value) || 0;
            return {
              service_date: row.service_date,
              service_name: row.service_name,
              covers,
              sph,
            };
          },
        };
      }

      function buildContext(row) {
        const wrapper = document.createElement("div");
        const reasons = row.suggestion.reason_codes?.join(", ") || "n/a";
        const reasonLine = document.createElement("div");
        const reasonLabel = document.createElement("strong");
        reasonLabel.textContent = "Reason codes:";
        reasonLine.appendChild(reasonLabel);
        reasonLine.appendChild(document.createTextNode(` ${reasons}`));
        wrapper.appendChild(reasonLine);

        const actuals = document.createElement("div");
        actuals.className = "context-list";
        const actualsLabel = document.createElement("strong");
        actualsLabel.textContent = "Recent actuals";
        actuals.appendChild(actualsLabel);
        if (row.recent_actuals.length === 0) {
          const empty = document.createElement("div");
          empty.textContent = "No comparable actuals found.";
          actuals.appendChild(empty);
        } else {
          row.recent_actuals.forEach((item) => {
            const line = document.createElement("div");
            const covers = item.covers ?? "-";
            const sph = item.sph ?? "-";
            line.textContent = `${item.service_date}: ${covers} covers, ` +
              `${formatCurrency(item.sales_gbp)} sales, SPH ${sph}`;
            actuals.appendChild(line);
          });
        }

        const variance = document.createElement("div");
        variance.className = "context-list";
        const varianceLabel = document.createElement("strong");
        varianceLabel.textContent = "Last forecast variance";
        variance.appendChild(varianceLabel);
        if (!row.last_variance) {
          const empty = document.createElement("div");
          empty.textContent = "No variance history yet.";
          variance.appendChild(empty);
        } else {
          const line = document.createElement("div");
          const coversDelta = row.last_variance.covers_delta ?? "-";
          const coversPct = row.last_variance.covers_delta_pct ?? "-";
          const salesDelta = row.last_variance.sales_delta ?? "-";
          line.textContent = `Covers: ${coversDelta} (${coversPct}), Sales: ${salesDelta}`;
          variance.appendChild(line);
        }

        const bookings = document.createElement("div");
        bookings.className = "context-list";
        const bookingsLabel = document.createElement("strong");
        bookingsLabel.textContent = "Bookings & pace";
        bookings.appendChild(bookingsLabel);
        if (!row.booking_context) {
          const empty = document.createElement("div");
          empty.textContent = "Booking pace not available.";
          bookings.appendChild(empty);
        } else {
          const line = document.createElement("div");
          const expected = row.booking_context.expected_final ?? "n/a";
          line.textContent = `Booked: ${row.booking_context.booked_so_far}, ` +
            `Expected final: ${expected}, Confidence ` +
            `${formatConfidence(row.booking_context.confidence)}`;
          bookings.appendChild(line);
        }

        wrapper.appendChild(actuals);
        wrapper.appendChild(variance);
        wrapper.appendChild(bookings);
        return wrapper;
      }

      function labelFor(text) {
        const label = document.createElement("label");
        label.textContent = text;
        return label;
      }

      function setStatus(text) {
        statusLine.textContent = text;
      }

      function updateHeader(data) {
        weekLabel.textContent = `Week starting ${data.week_start_date} (${data.timezone})`;
        driverMode.textContent = data.driver_mode || "-";
        approvalMode.textContent = data.require_approval ? "Approval required" : "Auto-approved";
        confidenceScore.textContent = formatConfidence(data.confidence);
        confidenceBanner.style.display = data.confidence < 0.5 ? "block" : "none";
        state.weekStartDate = data.week_start_date;
      }

      function buildGrid(rows) {
        grid.innerHTML = "";
        state.rows = [];
        rows.forEach((row, index) => {
          const built = buildRow(row, index);
          grid.appendChild(built.card);
          state.rows.push(built);
        });
      }

      async function loadContext() {
        setStatus("Loading context...");
        const url = new URL("/cadence/forecast/context", window.location.origin);
        url.searchParams.set("tenant_id", tenantId);
        url.searchParams.set("site_id", siteId);
        if (weekStart) url.searchParams.set("week_start", weekStart);

        const response = await fetch(url.toString());
        if (!response.ok) {
          setStatus("Failed to load context.");
          return;
        }
        const data = await response.json();
        updateHeader(data);
        buildGrid(data.rows || []);
        setStatus("Context loaded.");
      }

      function buildSubmissionPayload() {
        return {
          actor_id: params.get("actor_id") || "42",
          week_start_date: state.weekStartDate || weekStart,
          idempotency_key: state.submissionKey,
          lines: state.rows.map((row) => row.getPayload()),
          assumptions_text: null,
        };
      }

      async function submitForecast() {
        if (!state.submissionKey) {
          state.submissionKey = window.crypto?.randomUUID
            ? window.crypto.randomUUID()
            : "submission-" + Date.now();
        }
        setStatus("Submitting forecast...");
        const url = new URL("/cadence/forecast/submit", window.location.origin);
        url.searchParams.set("tenant_id", tenantId);
        url.searchParams.set("site_id", siteId);

        const response = await fetch(url.toString(), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(buildSubmissionPayload()),
        });
        if (!response.ok) {
          setStatus("Submission failed. Please retry.");
          return;
        }
        const result = await response.json();
        setStatus(`Forecast ${result.status}. Version ${result.forecast_version_id}.`);
      }

      document.getElementById("apply-all").addEventListener("click", () => {
        state.rows.forEach((row) => row.applySuggestion());
      });

      document.getElementById("submit-forecast").addEventListener("click", submitForecast);

      loadContext();
    </script>
  </body>
</html>
"""
