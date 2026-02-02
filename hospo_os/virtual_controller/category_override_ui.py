from __future__ import annotations

from hospo_os.virtual_controller.line_categorization import OVERHEAD_TAXONOMY


def render_category_override_page() -> str:
    category_options = "\n".join(
        f'<option value="{category.category_id}">{category.label}</option>'
        for category in OVERHEAD_TAXONOMY
    )
    return f"""<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Category Override - Hospo OS</title>
    <style>
      @import url("https://fonts.googleapis.com/css2?family=Lexend:wght@300;400;500;600;700&family=Playfair+Display:wght@600;700&display=swap");

      :root {{
        --ink: #1b1a17;
        --muted: #5f5b52;
        --bg: #efe9df;
        --panel: #fff8f0;
        --accent: #bf5b2b;
        --accent-2: #1f7a6b;
        --accent-soft: #f6dccd;
        --accent-cool: #d3efe9;
        --line: #e1d6c7;
        --shadow: 0 24px 60px rgba(24, 19, 12, 0.18);
      }}

      * {{
        box-sizing: border-box;
      }}

      body {{
        margin: 0;
        font-family: "Lexend", sans-serif;
        color: var(--ink);
        min-height: 100vh;
        background: radial-gradient(circle at 10% 15%, #fff2e4 0%, var(--bg) 45%, #e7ddd1 100%);
        position: relative;
        overflow-x: hidden;
      }}

      .glow {{
        position: absolute;
        width: 240px;
        height: 240px;
        border-radius: 50%;
        background: radial-gradient(circle, rgba(191, 91, 43, 0.25), transparent 70%);
        top: -60px;
        right: -60px;
        filter: blur(10px);
        z-index: 0;
      }}

      .glow.secondary {{
        width: 300px;
        height: 300px;
        top: 60%;
        left: -120px;
        background: radial-gradient(circle, rgba(31, 122, 107, 0.25), transparent 70%);
      }}

      main {{
        position: relative;
        z-index: 1;
        max-width: 960px;
        margin: 0 auto;
        padding: 40px 20px 60px;
      }}

      header {{
        display: grid;
        gap: 10px;
        margin-bottom: 24px;
      }}

      h1 {{
        margin: 0;
        font-family: "Playfair Display", serif;
        font-size: clamp(28px, 4vw, 38px);
        letter-spacing: -0.5px;
      }}

      p.subtitle {{
        margin: 0;
        color: var(--muted);
        font-size: 14px;
        max-width: 720px;
      }}

      .layout {{
        display: grid;
        gap: 18px;
      }}

      .card {{
        background: var(--panel);
        border: 1px solid var(--line);
        border-radius: 18px;
        padding: 20px;
        box-shadow: var(--shadow);
        animation: float-in 0.6s ease both;
      }}

      .card h2 {{
        margin: 0 0 12px;
        font-size: 18px;
      }}

      form {{
        display: grid;
        gap: 16px;
      }}

      .grid {{
        display: grid;
        gap: 12px;
      }}

      .grid.two {{
        grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      }}

      label {{
        font-size: 12px;
        color: var(--muted);
        display: grid;
        gap: 6px;
      }}

      input[type="text"],
      textarea,
      select {{
        font-family: inherit;
        font-size: 14px;
        padding: 10px 12px;
        border-radius: 12px;
        border: 1px solid var(--line);
        background: #fff;
      }}

      textarea {{
        min-height: 90px;
        resize: vertical;
      }}

      .actions {{
        display: flex;
        flex-wrap: wrap;
        gap: 10px;
      }}

      button {{
        border: none;
        border-radius: 999px;
        padding: 10px 18px;
        font-size: 13px;
        font-family: inherit;
        cursor: pointer;
        transition: transform 0.2s ease, box-shadow 0.2s ease;
      }}

      button.primary {{
        background: var(--accent);
        color: #fff;
        box-shadow: 0 8px 20px rgba(191, 91, 43, 0.3);
      }}

      button.secondary {{
        background: #fff;
        color: var(--accent-2);
        border: 1px solid var(--accent-cool);
      }}

      button:disabled {{
        opacity: 0.6;
        cursor: not-allowed;
        transform: none;
      }}

      .notice {{
        background: #fff1e8;
        border: 1px solid var(--accent-soft);
        color: #8b3f1e;
        padding: 12px 14px;
        border-radius: 12px;
        font-size: 12px;
      }}

      .results {{
        display: grid;
        gap: 10px;
        font-size: 13px;
      }}

      .result-row {{
        display: grid;
        gap: 6px;
        padding: 10px 12px;
        border-radius: 12px;
        background: #fff;
        border: 1px solid var(--line);
      }}

      .pill {{
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 4px 10px;
        border-radius: 999px;
        background: var(--accent-cool);
        color: #165f54;
        font-size: 11px;
        font-weight: 600;
      }}

      @keyframes float-in {{
        from {{
          opacity: 0;
          transform: translateY(10px);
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
        <h1>Category override</h1>
        <p class="subtitle">
          Correct a category on a single invoice line and teach the controller how to
          map future lines from the same supplier and keyword.
        </p>
      </header>

      <div class="layout">
        <section class="card">
          <h2>Override details</h2>
          <form id="overrideForm">
            <div class="grid two">
              <label>
                Tenant ID
                <input type="text" name="tenant_id" id="tenant_id" required />
              </label>
              <label>
                Actor ID
                <input type="text" name="actor_id" id="actor_id" required />
              </label>
              <label>
                Invoice ID
                <input type="text" name="invoice_id" id="invoice_id" required />
              </label>
              <label>
                Line ID
                <input type="text" name="line_id" id="line_id" required />
              </label>
              <label>
                Supplier key
                <input type="text" name="supplier_key" id="supplier_key" required />
              </label>
              <label>
                Category
                <select name="category_id" id="category_id" required>
                  <option value="" disabled selected>Select category</option>
                  {category_options}
                </select>
              </label>
            </div>

            <label>
              Line description
              <textarea name="line_description" id="line_description" required></textarea>
            </label>
            <label>
              Override reason (optional)
              <textarea name="override_reason" id="override_reason"></textarea>
            </label>

            <div class="notice">
              We will learn supplier + keyword mappings from the description to improve
              future categorisation accuracy.
            </div>
            <div class="actions">
              <button class="primary" type="submit">Apply override</button>
              <button class="secondary" type="reset">Clear form</button>
            </div>
          </form>
        </section>

        <section class="card">
          <h2>Latest response</h2>
          <div class="results" id="results">
            <div class="result-row">Awaiting override request.</div>
          </div>
        </section>
      </div>
    </main>
    <script>
      const form = document.getElementById("overrideForm");
      const results = document.getElementById("results");

      const renderResult = (payload, isError = false) => {{
        results.innerHTML = "";
        const row = document.createElement("div");
        row.className = "result-row";
        if (isError) {{
          row.innerHTML = `<span class="pill">Error</span><div>${{payload}}</div>`;
        }} else {{
          const learnedKeywords =
            (payload.learned_keywords || []).join(", ") || "None";
          row.innerHTML = `
            <span class="pill">Override saved</span>
            <div><strong>Invoice:</strong> ${{payload.invoice_id}}</div>
            <div><strong>Line:</strong> ${{payload.line_id}}</div>
            <div><strong>Category:</strong> ${{payload.category_id}}</div>
            <div><strong>Learned keywords:</strong> ${{learnedKeywords}}</div>
            <div><strong>Audit ID:</strong> ${{payload.audit_id}}</div>
          `;
        }}
        results.appendChild(row);
      }};

      form.addEventListener("submit", async (event) => {{
        event.preventDefault();
        const payload = {{
          tenant_id: document.getElementById("tenant_id").value.trim(),
          actor_id: document.getElementById("actor_id").value.trim(),
          invoice_id: document.getElementById("invoice_id").value.trim(),
          line_id: document.getElementById("line_id").value.trim(),
          supplier_key: document.getElementById("supplier_key").value.trim(),
          category_id: document.getElementById("category_id").value,
          line_description: document.getElementById("line_description").value.trim(),
          override_reason: document.getElementById("override_reason").value.trim() || null,
        }};
        try {{
          const response = await fetch("/virtual-controller/category-override", {{
            method: "POST",
            headers: {{ "Content-Type": "application/json" }},
            body: JSON.stringify(payload),
          }});
          const data = await response.json();
          if (!response.ok) {{
            throw new Error(data.detail || "Override failed");
          }}
          renderResult(data);
        }} catch (error) {{
          renderResult(error.message || "Override failed", true);
        }}
      }});
    </script>
  </body>
</html>"""


__all__ = ["render_category_override_page"]
