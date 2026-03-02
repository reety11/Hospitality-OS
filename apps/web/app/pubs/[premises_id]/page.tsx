import Link from "next/link";
import { notFound, redirect } from "next/navigation";

type PubsPremisesSourceRow = {
  source_system: string;
  source_record_id: string;
  source_name: string | null;
  source_payload: unknown;
  match_confidence: number | null;
  match_method: string | null;
  observed_at: string | null;
  created_at: string | null;
};

type PubsSignalRow = {
  signal_type: string;
  signal_value: string | null;
  signal_confidence: number | null;
  is_primary: boolean | null;
  source: string | null;
  source_id: string | null;
  numeric_value: number | null;
  signal_payload: unknown;
  observed_at: string | null;
  created_at: string | null;
};

type PubsLinkedCompany = {
  company_id: string;
  company_number: string | null;
  company_name: string | null;
  status: string | null;
  registered_address: string | null;
  sic_codes: string[];
  relationship_type: string | null;
  confidence_score: number | null;
  match_method: string | null;
  match_score: number | null;
  match_explanation: string | null;
  matched_at: string | null;
};

type PubsRankingRow = {
  target_type: string;
  score_total: number | null;
  reason_summary: string | null;
  score_components_json: unknown;
  computed_at: string | null;
};

type PubsPremisesDetailResponse = {
  premises_id: string;
  name: string | null;
  address: string | null;
  postcode: string | null;
  borough: string | null;
  status: string | null;
  lat: number | null;
  lon: number | null;
  last_seen_at: string | null;
  linked_sources: PubsPremisesSourceRow[];
  signals: PubsSignalRow[];
  linked_company: PubsLinkedCompany | null;
  latest_rankings: PubsRankingRow[];
};

type PubsPremisesNotesResponse = {
  premises_id: string;
  stage: string | null;
  notes: string | null;
  tenure: string | null;
  title_number: string | null;
  freehold_likelihood: number | null;
  asking_price_gbp: number | null;
  broker: string | null;
  last_title_check_date: string | null;
  updated_at: string | null;
  updated_by: string | null;
};

const STAGE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "shortlisted", label: "Shortlisted" },
  { value: "contacted", label: "Contacted" },
  { value: "in_diligence", label: "In diligence" },
  { value: "pass", label: "Pass" },
];
const TENURE_OPTIONS: Array<{ value: string; label: string }> = [
  { value: "freehold", label: "Freehold" },
  { value: "leasehold", label: "Leasehold" },
  { value: "unknown", label: "Unknown" },
];

function getApiBaseUrl(): string {
  return process.env.API_BASE_URL?.trim() || "http://127.0.0.1:8000";
}

function getApiHeaders(): HeadersInit {
  const headers: HeadersInit = {};
  const apiBearerToken = process.env.API_BEARER_TOKEN?.trim();
  if (apiBearerToken) {
    headers.Authorization = `Bearer ${apiBearerToken}`;
  }
  return headers;
}

function formatAddress(address: string | null, postcode: string | null): string {
  const cleanAddress = address?.trim();
  const cleanPostcode = postcode?.trim();
  if (cleanAddress && cleanPostcode) {
    return `${cleanAddress}, ${cleanPostcode}`;
  }
  if (cleanAddress) {
    return cleanAddress;
  }
  if (cleanPostcode) {
    return cleanPostcode;
  }
  return "Unknown";
}

function formatDateTime(value: string | null): string {
  if (!value) {
    return "Unknown";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString("en-GB", {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "UTC",
    timeZoneName: "short",
  });
}

function formatDateInput(value: string | null): string {
  if (!value) {
    return "";
  }
  return value.slice(0, 10);
}

function scoreText(value: number | null): string {
  if (typeof value !== "number") {
    return "n/a";
  }
  return value.toFixed(3);
}

function signalValue(signal: PubsSignalRow): string {
  if (signal.signal_value && signal.signal_value.trim()) {
    return signal.signal_value;
  }
  if (typeof signal.numeric_value === "number") {
    return signal.numeric_value.toString();
  }
  return "n/a";
}

function buildGoogleMapsUrl(detail: PubsPremisesDetailResponse): string | null {
  const hasCoordinates = typeof detail.lat === "number" && typeof detail.lon === "number";
  if (hasCoordinates) {
    return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(
      `${detail.lat},${detail.lon}`,
    )}`;
  }

  const searchText = formatAddress(detail.address, detail.postcode);
  if (searchText === "Unknown") {
    return null;
  }
  return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(searchText)}`;
}

async function fetchPremisesDetail(premisesId: string): Promise<PubsPremisesDetailResponse> {
  const url = new URL(`/api/v1/pubs/premises/${encodeURIComponent(premisesId)}`, getApiBaseUrl());

  const response = await fetch(url.toString(), {
    cache: "no-store",
    headers: getApiHeaders(),
  });

  if (response.status === 404) {
    notFound();
  }
  if (!response.ok) {
    throw new Error(`Failed to load premise detail (${response.status})`);
  }

  return (await response.json()) as PubsPremisesDetailResponse;
}

async function fetchPremisesNotes(premisesId: string): Promise<PubsPremisesNotesResponse> {
  const url = new URL(`/api/v1/pubs/premises/${encodeURIComponent(premisesId)}/notes`, getApiBaseUrl());

  const response = await fetch(url.toString(), {
    cache: "no-store",
    headers: getApiHeaders(),
  });

  if (!response.ok) {
    throw new Error(`Failed to load premise notes (${response.status})`);
  }

  return (await response.json()) as PubsPremisesNotesResponse;
}

async function savePremisesNotesAction(premisesId: string, formData: FormData): Promise<void> {
  "use server";

  const stageValue = formData.get("stage");
  const notesValue = formData.get("notes");
  const tenureValue = formData.get("tenure");
  const titleNumberValue = formData.get("title_number");
  const freeholdLikelihoodValue = formData.get("freehold_likelihood");
  const askingPriceValue = formData.get("asking_price_gbp");
  const brokerValue = formData.get("broker");
  const lastTitleCheckDateValue = formData.get("last_title_check_date");

  const stage =
    typeof stageValue === "string" && stageValue.trim() ? stageValue.trim() : null;
  const notes =
    typeof notesValue === "string" && notesValue.trim() ? notesValue.trim() : null;
  const tenure =
    typeof tenureValue === "string" && tenureValue.trim() ? tenureValue.trim() : null;
  const titleNumber =
    typeof titleNumberValue === "string" && titleNumberValue.trim() ? titleNumberValue.trim() : null;
  const freeholdLikelihoodText =
    typeof freeholdLikelihoodValue === "string" ? freeholdLikelihoodValue.trim() : "";
  const freeholdLikelihoodParsed = Number(freeholdLikelihoodText);
  const freeholdLikelihood =
    freeholdLikelihoodText && Number.isFinite(freeholdLikelihoodParsed)
      ? freeholdLikelihoodParsed
      : null;
  const askingPriceText = typeof askingPriceValue === "string" ? askingPriceValue.trim() : "";
  const askingPriceParsed = Number(askingPriceText);
  const askingPriceGbp = askingPriceText && Number.isFinite(askingPriceParsed) ? askingPriceParsed : null;
  const broker =
    typeof brokerValue === "string" && brokerValue.trim() ? brokerValue.trim() : null;
  const lastTitleCheckDate =
    typeof lastTitleCheckDateValue === "string" && lastTitleCheckDateValue.trim()
      ? lastTitleCheckDateValue.trim()
      : null;

  const url = new URL(`/api/v1/pubs/premises/${encodeURIComponent(premisesId)}/notes`, getApiBaseUrl());
  const response = await fetch(url.toString(), {
    method: "POST",
    cache: "no-store",
    headers: {
      ...getApiHeaders(),
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      stage,
      notes,
      tenure,
      title_number: titleNumber,
      freehold_likelihood: freeholdLikelihood,
      asking_price_gbp: askingPriceGbp,
      broker,
      last_title_check_date: lastTitleCheckDate,
    }),
  });

  if (!response.ok) {
    throw new Error(`Failed to save notes (${response.status})`);
  }

  redirect(`/pubs/${encodeURIComponent(premisesId)}?notes_saved=1`);
}

function sourceIdSummary(linkedSources: PubsPremisesSourceRow[]): Array<[string, string]> {
  const grouped = new Map<string, Set<string>>();
  for (const source of linkedSources) {
    const ids = grouped.get(source.source_system) ?? new Set<string>();
    ids.add(source.source_record_id);
    grouped.set(source.source_system, ids);
  }

  return Array.from(grouped.entries())
    .map(([sourceSystem, ids]) => [sourceSystem, Array.from(ids).sort().join(", ")] as [string, string])
    .sort((left, right) => left[0].localeCompare(right[0]));
}

export default async function PubsPremisesDetailPage({
  params,
  searchParams,
}: {
  params: { premises_id: string };
  searchParams?: { notes_saved?: string };
}) {
  const [detail, leadNotes] = await Promise.all([
    fetchPremisesDetail(params.premises_id),
    fetchPremisesNotes(params.premises_id),
  ]);
  const saveNotes = savePremisesNotesAction.bind(null, detail.premises_id);
  const mapUrl = buildGoogleMapsUrl(detail);
  const sourcesSummary = sourceIdSummary(detail.linked_sources);
  const notesSaved = searchParams?.notes_saved === "1";

  return (
    <div>
      <p>
        <Link href="/pubs" style={{ textDecoration: "underline" }}>
          Back to leads
        </Link>
      </p>

      <h1>{detail.name?.trim() || "Unknown premise"}</h1>
      <p className="muted">Premises ID: {detail.premises_id}</p>

      <section style={{ marginTop: 20 }}>
        <h2>Premise Info</h2>
        <p>
          <strong>Address:</strong> {formatAddress(detail.address, detail.postcode)}
        </p>
        <p>
          <strong>Borough:</strong> {detail.borough ?? "Unknown"}
        </p>
        <p>
          <strong>Status:</strong> {detail.status ?? "Unknown"}
        </p>
        <p>
          <strong>Last seen:</strong> {formatDateTime(detail.last_seen_at)}
        </p>
        {mapUrl ? (
          <p>
            <a href={mapUrl} target="_blank" rel="noreferrer" style={{ textDecoration: "underline" }}>
              Open in Google Maps
            </a>
          </p>
        ) : null}
      </section>

      <section style={{ marginTop: 24 }}>
        <h2>Operator Notes</h2>
        {notesSaved ? <p className="muted">Notes saved.</p> : null}
        <form action={saveNotes}>
          <div style={{ marginBottom: 12 }}>
            <label htmlFor="stage">
              <strong>Stage</strong>
            </label>
            <div>
              <select
                id="stage"
                name="stage"
                defaultValue={leadNotes.stage ?? ""}
                style={{ marginTop: 6, minWidth: 240 }}
              >
                <option value="">Unspecified</option>
                {STAGE_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div style={{ marginBottom: 12 }}>
            <label htmlFor="notes">
              <strong>Notes</strong>
            </label>
            <div>
              <textarea
                id="notes"
                name="notes"
                defaultValue={leadNotes.notes ?? ""}
                rows={6}
                style={{ marginTop: 6, width: "100%", maxWidth: 680 }}
              />
            </div>
          </div>
          <div style={{ marginBottom: 12 }}>
            <label htmlFor="tenure">
              <strong>Tenure</strong>
            </label>
            <div>
              <select
                id="tenure"
                name="tenure"
                defaultValue={leadNotes.tenure ?? ""}
                style={{ marginTop: 6, minWidth: 240 }}
              >
                <option value="">Unspecified</option>
                {TENURE_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div style={{ marginBottom: 12 }}>
            <label htmlFor="title_number">
              <strong>Title number</strong>
            </label>
            <div>
              <input
                id="title_number"
                name="title_number"
                type="text"
                defaultValue={leadNotes.title_number ?? ""}
                style={{ marginTop: 6, width: "100%", maxWidth: 360 }}
              />
            </div>
          </div>
          <div
            style={{
              display: "grid",
              gap: 12,
              gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
              marginBottom: 12,
              maxWidth: 680,
            }}
          >
            <label htmlFor="freehold_likelihood">
              <strong>Freehold likelihood (0-1)</strong>
              <input
                id="freehold_likelihood"
                name="freehold_likelihood"
                type="number"
                min="0"
                max="1"
                step="0.01"
                defaultValue={leadNotes.freehold_likelihood?.toString() ?? ""}
                style={{ marginTop: 6, width: "100%" }}
              />
            </label>
            <label htmlFor="asking_price_gbp">
              <strong>Asking price (GBP)</strong>
              <input
                id="asking_price_gbp"
                name="asking_price_gbp"
                type="number"
                min="0"
                step="0.01"
                defaultValue={leadNotes.asking_price_gbp?.toString() ?? ""}
                style={{ marginTop: 6, width: "100%" }}
              />
            </label>
          </div>
          <div style={{ marginBottom: 12 }}>
            <label htmlFor="broker">
              <strong>Broker</strong>
            </label>
            <div>
              <input
                id="broker"
                name="broker"
                type="text"
                defaultValue={leadNotes.broker ?? ""}
                style={{ marginTop: 6, width: "100%", maxWidth: 360 }}
              />
            </div>
          </div>
          <div style={{ marginBottom: 12 }}>
            <label htmlFor="last_title_check_date">
              <strong>Last title check date</strong>
            </label>
            <div>
              <input
                id="last_title_check_date"
                name="last_title_check_date"
                type="date"
                defaultValue={formatDateInput(leadNotes.last_title_check_date)}
                style={{ marginTop: 6 }}
              />
            </div>
          </div>
          <button type="submit">Save notes</button>
        </form>
        {leadNotes.updated_at ? (
          <p className="muted">
            Last updated {formatDateTime(leadNotes.updated_at)} by {leadNotes.updated_by ?? "operator"}
          </p>
        ) : (
          <p className="muted">No notes saved yet.</p>
        )}
      </section>

      <section style={{ marginTop: 24 }}>
        <h2>Latest Rankings</h2>
        <div style={{ overflowX: "auto" }}>
          <table style={{ borderCollapse: "collapse", width: "100%" }}>
            <thead>
              <tr>
                <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>
                  Target type
                </th>
                <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>
                  Score
                </th>
                <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>
                  Reason summary
                </th>
                <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>
                  Computed at
                </th>
              </tr>
            </thead>
            <tbody>
              {detail.latest_rankings.length === 0 ? (
                <tr>
                  <td colSpan={4} style={{ padding: "12px 8px" }}>
                    No rankings available.
                  </td>
                </tr>
              ) : (
                detail.latest_rankings.map((ranking) => (
                  <tr key={ranking.target_type}>
                    <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                      {ranking.target_type}
                    </td>
                    <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                      {scoreText(ranking.score_total)}
                    </td>
                    <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                      {ranking.reason_summary ?? "n/a"}
                    </td>
                    <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                      {formatDateTime(ranking.computed_at)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section style={{ marginTop: 24 }}>
        <h2>Signals</h2>
        <div style={{ overflowX: "auto" }}>
          <table style={{ borderCollapse: "collapse", width: "100%" }}>
            <thead>
              <tr>
                <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>Type</th>
                <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>Value</th>
                <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>
                  Confidence
                </th>
                <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>Source</th>
                <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>
                  Observed at
                </th>
              </tr>
            </thead>
            <tbody>
              {detail.signals.length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ padding: "12px 8px" }}>
                    No signals available.
                  </td>
                </tr>
              ) : (
                detail.signals.map((signal) => (
                  <tr key={signal.signal_type}>
                    <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>{signal.signal_type}</td>
                    <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                      {signalValue(signal)}
                    </td>
                    <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                      {scoreText(signal.signal_confidence)}
                    </td>
                    <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                      {signal.source ?? "unknown"}
                      {signal.source_id ? ` (${signal.source_id})` : ""}
                    </td>
                    <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                      {formatDateTime(signal.observed_at)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section style={{ marginTop: 24 }}>
        <h2>Sources</h2>
        {sourcesSummary.length === 0 ? (
          <p className="muted">No linked source records.</p>
        ) : (
          <ul>
            {sourcesSummary.map(([sourceSystem, ids]) => (
              <li key={sourceSystem}>
                <strong>{sourceSystem}</strong>: {ids}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section style={{ marginTop: 24 }}>
        <h2>Company</h2>
        {detail.linked_company ? (
          <div>
            <p>
              <strong>Name:</strong> {detail.linked_company.company_name ?? "Unknown"}
            </p>
            <p>
              <strong>Company number:</strong> {detail.linked_company.company_number ?? "Unknown"}
            </p>
            <p>
              <strong>Status:</strong> {detail.linked_company.status ?? "Unknown"}
            </p>
            <p>
              <strong>Registered address:</strong> {detail.linked_company.registered_address ?? "Unknown"}
            </p>
            <p>
              <strong>Relationship:</strong> {detail.linked_company.relationship_type ?? "Unknown"}
            </p>
            <p>
              <strong>Match score:</strong> {scoreText(detail.linked_company.match_score)}
            </p>
            <p>
              <strong>Matched at:</strong> {formatDateTime(detail.linked_company.matched_at)}
            </p>
          </div>
        ) : (
          <p className="muted">No linked company.</p>
        )}
      </section>
    </div>
  );
}
