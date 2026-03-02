import Link from "next/link";

type ResearchSearchParams = {
  target_type?: string | string[];
  min_score?: string | string[];
  borough?: string | string[];
  status?: string | string[];
};

type StatusFilter = "open" | "closed" | "unknown";
type TargetTypeFilter = "recently_closed" | "operating_independent";

type LeadsFilters = {
  targetType?: TargetTypeFilter;
  minScore?: number;
  borough?: string;
  status?: StatusFilter;
};

type PubsLeadRow = {
  premises_id: string;
  name: string | null;
  address: string | null;
  postcode: string | null;
  score_total: number;
  reason_summary: string | null;
};

type PubsLeadsResponse = {
  items: PubsLeadRow[];
};

type PubsPremisesNotesResponse = {
  premises_id: string;
  stage: string | null;
  tenure: string | null;
  last_title_check_date: string | null;
};

type ResearchQueueItem = {
  lead: PubsLeadRow;
  notes: PubsPremisesNotesResponse;
};

const TARGET_TYPE_OPTIONS: readonly TargetTypeFilter[] = [
  "recently_closed",
  "operating_independent",
];
const STATUS_OPTIONS: readonly StatusFilter[] = ["open", "closed", "unknown"];

function firstSearchParam(value: string | string[] | undefined): string | undefined {
  if (Array.isArray(value)) {
    return value[0];
  }
  return value;
}

function parseFilters(searchParams: ResearchSearchParams): LeadsFilters {
  const rawTargetType = firstSearchParam(searchParams.target_type);
  const targetType = TARGET_TYPE_OPTIONS.includes(rawTargetType as TargetTypeFilter)
    ? (rawTargetType as TargetTypeFilter)
    : undefined;

  const rawMinScore = firstSearchParam(searchParams.min_score)?.trim();
  const parsedMinScore = rawMinScore ? Number(rawMinScore) : NaN;
  const minScore =
    Number.isFinite(parsedMinScore) && parsedMinScore >= 0 && parsedMinScore <= 1
      ? parsedMinScore
      : undefined;

  const borough = firstSearchParam(searchParams.borough)?.trim() || undefined;

  const rawStatus = firstSearchParam(searchParams.status);
  const status = STATUS_OPTIONS.includes(rawStatus as StatusFilter)
    ? (rawStatus as StatusFilter)
    : undefined;

  return { targetType, minScore, borough, status };
}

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

async function fetchLeads(filters: LeadsFilters): Promise<PubsLeadRow[]> {
  const url = new URL("/api/v1/pubs/leads", getApiBaseUrl());
  if (filters.targetType) {
    url.searchParams.set("target_type", filters.targetType);
  }
  if (typeof filters.minScore === "number") {
    url.searchParams.set("min_score", String(filters.minScore));
  }
  if (filters.borough) {
    url.searchParams.set("borough", filters.borough);
  }
  if (filters.status) {
    url.searchParams.set("status", filters.status);
  }

  const response = await fetch(url.toString(), {
    cache: "no-store",
    headers: getApiHeaders(),
  });
  if (!response.ok) {
    throw new Error(`Failed to load leads (${response.status})`);
  }

  const payload = (await response.json()) as PubsLeadsResponse;
  return payload.items ?? [];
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

function needsResearch(notes: PubsPremisesNotesResponse): boolean {
  const tenure = notes.tenure?.trim().toLowerCase() ?? "";
  return tenure === "" || tenure === "unknown" || !notes.last_title_check_date;
}

function displayTenure(tenure: string | null): string {
  if (!tenure) {
    return "Unspecified";
  }
  return tenure;
}

export default async function PubsResearchQueuePage({
  searchParams,
}: {
  searchParams: ResearchSearchParams;
}) {
  const filters = parseFilters(searchParams);
  const leads = await fetchLeads(filters);
  const queueItems = (
    await Promise.all(
      leads.map(async (lead) => ({
        lead,
        notes: await fetchPremisesNotes(lead.premises_id),
      })),
    )
  )
    .filter((item) => needsResearch(item.notes))
    .sort((left, right) => right.lead.score_total - left.lead.score_total);

  return (
    <div>
      <p>
        <Link href="/pubs" style={{ textDecoration: "underline" }}>
          Back to leads
        </Link>
      </p>

      <h1>Research Queue</h1>
      <p className="muted">
        Leads missing title research (tenure unknown/blank or no last title check date), sorted by score.
      </p>

      <form method="get" style={{ display: "grid", gap: 12, margin: "20px 0" }}>
        <div style={{ display: "grid", gap: 8, gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))" }}>
          <label>
            Target type
            <select
              name="target_type"
              defaultValue={filters.targetType ?? ""}
              style={{ width: "100%", marginTop: 4 }}
            >
              <option value="">All</option>
              <option value="recently_closed">recently_closed</option>
              <option value="operating_independent">operating_independent</option>
            </select>
          </label>

          <label>
            Min score
            <input
              type="number"
              step="0.01"
              min="0"
              max="1"
              name="min_score"
              defaultValue={filters.minScore?.toString() ?? ""}
              style={{ width: "100%", marginTop: 4 }}
            />
          </label>

          <label>
            Borough
            <input
              type="text"
              name="borough"
              defaultValue={filters.borough ?? ""}
              placeholder="e.g. Camden"
              style={{ width: "100%", marginTop: 4 }}
            />
          </label>

          <label>
            Status
            <select name="status" defaultValue={filters.status ?? ""} style={{ width: "100%", marginTop: 4 }}>
              <option value="">All</option>
              <option value="open">open</option>
              <option value="closed">closed</option>
              <option value="unknown">unknown</option>
            </select>
          </label>
        </div>

        <div style={{ display: "flex", gap: 8 }}>
          <button type="submit">Apply filters</button>
          <Link href="/pubs/research" style={{ alignSelf: "center", textDecoration: "underline" }}>
            Clear
          </Link>
        </div>
      </form>

      <div style={{ overflowX: "auto" }}>
        <table style={{ borderCollapse: "collapse", width: "100%" }}>
          <thead>
            <tr>
              <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>Name</th>
              <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>
                Address / postcode
              </th>
              <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>Score</th>
              <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>Tenure</th>
              <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>
                Last title check
              </th>
              <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>Stage</th>
              <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>Detail</th>
            </tr>
          </thead>
          <tbody>
            {queueItems.length === 0 ? (
              <tr>
                <td colSpan={7} style={{ padding: "12px 8px" }}>
                  No leads currently need title research for these filters.
                </td>
              </tr>
            ) : (
              queueItems.map((item) => (
                <tr key={item.lead.premises_id}>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {item.lead.name ?? "Unknown"}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {formatAddress(item.lead.address, item.lead.postcode)}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {item.lead.score_total.toFixed(3)}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {displayTenure(item.notes.tenure)}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {item.notes.last_title_check_date ?? "Not checked"}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {item.notes.stage ?? "Unspecified"}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    <Link href={`/pubs/${item.lead.premises_id}`} style={{ textDecoration: "underline" }}>
                      Update research
                    </Link>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
