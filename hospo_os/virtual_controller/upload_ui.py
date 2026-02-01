from __future__ import annotations


def render_manual_upload_page() -> str:
    return """<!DOCTYPE html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>Bulk PDF Upload - Hospo OS</title>
    <style>
      @import url("https://fonts.googleapis.com/css2?family=Lexend:wght@300;400;500;600;700&family=Playfair+Display:wght@600;700&display=swap");

      :root {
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
      }

      * {
        box-sizing: border-box;
      }

      body {
        margin: 0;
        font-family: "Lexend", sans-serif;
        color: var(--ink);
        min-height: 100vh;
        background: radial-gradient(circle at 15% 10%, #fff2e4 0%, var(--bg) 45%, #e7ddd1 100%);
        position: relative;
        overflow-x: hidden;
      }

      .glow {
        position: absolute;
        width: 260px;
        height: 260px;
        border-radius: 50%;
        background: radial-gradient(circle, rgba(191, 91, 43, 0.25), transparent 70%);
        top: -60px;
        right: -80px;
        filter: blur(10px);
        z-index: 0;
      }

      .glow.secondary {
        width: 320px;
        height: 320px;
        top: 60%;
        left: -120px;
        background: radial-gradient(circle, rgba(31, 122, 107, 0.25), transparent 70%);
      }

      main {
        position: relative;
        z-index: 1;
        max-width: 980px;
        margin: 0 auto;
        padding: 40px 20px 60px;
      }

      header {
        display: grid;
        gap: 10px;
        margin-bottom: 24px;
      }

      h1 {
        margin: 0;
        font-family: "Playfair Display", serif;
        font-size: clamp(28px, 4vw, 38px);
        letter-spacing: -0.5px;
      }

      p.subtitle {
        margin: 0;
        color: var(--muted);
        font-size: 14px;
        max-width: 680px;
      }

      .layout {
        display: grid;
        gap: 18px;
      }

      .card {
        background: var(--panel);
        border: 1px solid var(--line);
        border-radius: 18px;
        padding: 20px;
        box-shadow: var(--shadow);
        animation: float-in 0.6s ease both;
      }

      .card h2 {
        margin: 0 0 12px;
        font-size: 18px;
      }

      form {
        display: grid;
        gap: 16px;
      }

      .grid {
        display: grid;
        gap: 12px;
      }

      .grid.two {
        grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
      }

      label {
        font-size: 12px;
        color: var(--muted);
        display: grid;
        gap: 6px;
      }

      input[type="text"],
      input[type="file"] {
        font-family: inherit;
        font-size: 14px;
      }

      input[type="text"] {
        padding: 10px 12px;
        border-radius: 12px;
        border: 1px solid var(--line);
        background: #fff;
      }

      .dropzone {
        border: 1px dashed #c8b9a6;
        border-radius: 16px;
        padding: 16px;
        background: #fff;
        display: grid;
        gap: 10px;
      }

      .dropzone input[type="file"] {
        border: none;
        padding: 0;
      }

      .file-list {
        font-size: 13px;
        color: var(--muted);
        display: grid;
        gap: 6px;
      }

      .actions {
        display: flex;
        flex-wrap: wrap;
        gap: 10px;
      }

      button {
        border: none;
        border-radius: 999px;
        padding: 10px 18px;
        font-size: 13px;
        font-family: inherit;
        cursor: pointer;
        transition: transform 0.2s ease, box-shadow 0.2s ease;
      }

      button.primary {
        background: var(--accent);
        color: #fff;
        box-shadow: 0 8px 20px rgba(191, 91, 43, 0.3);
      }

      button.secondary {
        background: #fff;
        color: var(--accent-2);
        border: 1px solid var(--accent-cool);
      }

      button:disabled {
        opacity: 0.6;
        cursor: not-allowed;
        transform: none;
      }

      .notice {
        background: #fff1e8;
        border: 1px solid var(--accent-soft);
        color: #8b3f1e;
        padding: 12px 14px;
        border-radius: 12px;
        font-size: 12px;
      }

      .results {
        display: grid;
        gap: 10px;
        font-size: 13px;
      }

      .result-row {
        display: grid;
        gap: 6px;
        padding: 10px 12px;
        border-radius: 12px;
        background: #fff;
        border: 1px solid var(--line);
      }

      .pill {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 4px 10px;
        border-radius: 999px;
        background: var(--accent-cool);
        color: #165f54;
        font-size: 11px;
        font-weight: 600;
      }

      @keyframes float-in {
        from {
          opacity: 0;
          transform: translateY(10px);
        }
        to {
          opacity: 1;
          transform: translateY(0);
        }
      }

      @media (max-width: 640px) {
        main {
          padding: 28px 16px 40px;
        }
        .card {
          padding: 16px;
        }
      }
    </style>
  </head>
  <body>
    <div class="glow"></div>
    <div class="glow secondary"></div>
    <main>
      <header>
        <h1>Bulk PDF Upload</h1>
        <p class="subtitle">
          Drag in multiple invoice PDFs to kick off ingestion. Each file is stored to GCS,
          recorded as a document row, and emits an invoice.received event. Only Owner or
          Finance roles can upload by default.
        </p>
      </header>

      <div class="layout">
        <section class="card">
          <h2>Upload batch</h2>
          <form
            id="uploadForm"
            enctype="multipart/form-data"
            method="post"
            action="/virtual-controller/upload"
          >
            <div class="grid two">
              <label>
                Tenant ID
                <input
                  type="text"
                  name="tenant_id"
                  id="tenant_id"
                  placeholder="tenant_001"
                  required
                />
              </label>
              <label>
                Site ID (optional)
                <input type="text" name="site_id" id="site_id" placeholder="site_001" />
              </label>
              <label>
                Actor ID
                <input
                  type="text"
                  name="actor_id"
                  id="actor_id"
                  placeholder="telegram_user_id"
                  required
                />
              </label>
              <label>
                Correlation ID (optional)
                <input
                  type="text"
                  name="correlation_id"
                  id="correlation_id"
                  placeholder="upload_campaign_01"
                />
              </label>
              <label>
                Upload ID (optional)
                <input
                  type="text"
                  name="upload_id"
                  id="upload_id"
                  placeholder="batch-2026-02-01"
                />
              </label>
            </div>

            <div class="dropzone">
              <label>
                PDF files
                <input
                  type="file"
                  id="documents"
                  name="documents"
                  accept="application/pdf"
                  multiple
                  required
                />
              </label>
              <div class="file-list" id="fileList">No files selected.</div>
            </div>

            <div class="notice">
              PDFs only. Large batches may take a moment to process. Keep this tab open until
              the upload completes.
            </div>

            <div class="actions">
              <button class="primary" type="submit" id="submitBtn">Upload PDFs</button>
              <button class="secondary" type="button" id="clearBtn">Clear</button>
              <span class="pill" id="statusPill">Awaiting files</span>
            </div>
          </form>
        </section>

        <section class="card" id="resultsCard" hidden>
          <h2>Upload results</h2>
          <div class="results" id="results"></div>
        </section>
      </div>
    </main>

    <script>
      const form = document.getElementById("uploadForm");
      const fileInput = document.getElementById("documents");
      const fileList = document.getElementById("fileList");
      const submitBtn = document.getElementById("submitBtn");
      const clearBtn = document.getElementById("clearBtn");
      const statusPill = document.getElementById("statusPill");
      const resultsCard = document.getElementById("resultsCard");
      const results = document.getElementById("results");

      const params = new URLSearchParams(window.location.search);
      ["tenant_id", "site_id", "actor_id", "correlation_id", "upload_id"].forEach((field) => {
        const value = params.get(field);
        if (value) {
          const input = document.getElementById(field);
          if (input) {
            input.value = value;
          }
        }
      });

      function renderFileList() {
        const files = Array.from(fileInput.files || []);
        if (!files.length) {
          fileList.textContent = "No files selected.";
          statusPill.textContent = "Awaiting files";
          return;
        }
        statusPill.textContent = `${files.length} file${files.length === 1 ? "" : "s"} ready`;
        fileList.innerHTML = files
          .map((file) => `<div>• ${file.name} (${Math.round(file.size / 1024)} KB)</div>`)
          .join("");
      }

      fileInput.addEventListener("change", renderFileList);

      clearBtn.addEventListener("click", () => {
        form.reset();
        fileList.textContent = "No files selected.";
        statusPill.textContent = "Awaiting files";
        resultsCard.hidden = true;
        results.innerHTML = "";
      });

      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const files = Array.from(fileInput.files || []);
        if (!files.length) {
          statusPill.textContent = "Add at least one PDF";
          return;
        }
        submitBtn.disabled = true;
        statusPill.textContent = "Uploading...";
        resultsCard.hidden = true;
        results.innerHTML = "";

        try {
          const formData = new FormData(form);
          const response = await fetch(form.action, {
            method: "POST",
            body: formData,
          });
          const payload = await response.json();
          if (!response.ok) {
            throw new Error(payload.detail || "Upload failed");
          }

          statusPill.textContent = "Upload complete";
          resultsCard.hidden = false;
          results.innerHTML = `
            <div class="result-row">
              <strong>Batch ${payload.upload_id}</strong>
              <span>Ingest event: ${payload.ingest_event_id}</span>
              <span>Manifest: ${payload.manifest_gcs_uri}</span>
            </div>
          `;
          (payload.documents || []).forEach((doc) => {
            const row = document.createElement("div");
            row.className = "result-row";
            row.innerHTML = `
              <strong>${doc.file_name || "document"}</strong>
              <span>Document ID: ${doc.document_id}</span>
              <span>GCS: ${doc.gcs_uri}</span>
              <span>Event: ${doc.event_id}</span>
            `;
            results.appendChild(row);
          });
        } catch (error) {
          statusPill.textContent = "Upload failed";
          resultsCard.hidden = false;
          results.innerHTML = `<div class="result-row">${error.message}</div>`;
        } finally {
          submitBtn.disabled = false;
        }
      });
    </script>
  </body>
</html>
"""
