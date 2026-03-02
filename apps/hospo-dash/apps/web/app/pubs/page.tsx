import Link from "next/link";

type LeadsSearchParams = {
  target_type?: string | string[];
  min_score?: string | string[];
  borough?: string | string[];
  status?: string | string[];
  sort?: string | string[];
};

type ScoreSort = "score_desc" | "score_asc";
type StatusFilter = "open" | "closed" | "unknown";
type TargetTypeFilter = "recently_closed" | "operating_independent";

type LeadsFilters = {
  targetType?: TargetTypeFilter;
  minScore?: number;
  borough?: string;
  status?: StatusFilter;
  sort: ScoreSort;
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
  limit: number;
  offset: number;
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

function parseFilters(searchParams: LeadsSearchParams): LeadsFilters {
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

  const rawSort = firstSearchParam(searchParams.sort);
  const sort: ScoreSort = rawSort === "score_asc" ? "score_asc" : "score_desc";

  return { targetType, minScore, borough, status, sort };
}

function getApiBaseUrl(): string {
  return process.env.API_BASE_URL?.trim() || "http://127.0.0.1:8000";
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

  const headers: HeadersInit = {};
  const apiBearerToken = process.env.API_BEARER_TOKEN?.trim();
  if (apiBearerToken) {
    headers.Authorization = `Bearer ${apiBearerToken}`;
  }

  const response = await fetch(url.toString(), {
    cache: "no-store",
    headers,
  });
  if (!response.ok) {
    throw new Error(`Failed to load leads (${response.status})`);
  }

  const payload = (await response.json()) as PubsLeadsResponse;
  return payload.items ?? [];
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

export default async function PubsLeadsPage({
  searchParams,
}: {
  searchParams: LeadsSearchParams;
}) {
  const filters = parseFilters(searchParams);
  const leads = await fetchLeads(filters);
  const sortedLeads = [...leads].sort((left, right) => {
    return filters.sort === "score_asc"
      ? left.score_total - right.score_total
      : right.score_total - left.score_total;
  });

  return (
    <div>
      <h1>Pubs Leads</h1>
      <p className="muted">Browse ranked pub acquisition leads.</p>
      <p>
        <Link href="/pubs/research" style={{ textDecoration: "underline" }}>
          Open title research queue
        </Link>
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

          <label>
            Sort by score
            <select name="sort" defaultValue={filters.sort} style={{ width: "100%", marginTop: 4 }}>
              <option value="score_desc">Highest first</option>
              <option value="score_asc">Lowest first</option>
            </select>
          </label>
        </div>

        <div style={{ display: "flex", gap: 8 }}>
          <button type="submit">Apply filters</button>
          <Link href="/pubs" style={{ alignSelf: "center", textDecoration: "underline" }}>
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
              <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>
                Reason summary
              </th>
              <th style={{ borderBottom: "1px solid var(--border)", padding: "8px", textAlign: "left" }}>Detail</th>
            </tr>
          </thead>
          <tbody>
            {sortedLeads.length === 0 ? (
              <tr>
                <td colSpan={5} style={{ padding: "12px 8px" }}>
                  No leads found for current filters.
                </td>
              </tr>
            ) : (
              sortedLeads.map((lead) => (
                <tr key={lead.premises_id}>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {lead.name ?? "Unknown"}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {formatAddress(lead.address, lead.postcode)}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {lead.score_total.toFixed(3)}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    {lead.reason_summary ?? "No summary available"}
                  </td>
                  <td style={{ borderBottom: "1px solid var(--border)", padding: "8px" }}>
                    <Link href={`/pubs/${lead.premises_id}`} style={{ textDecoration: "underline" }}>
                      View details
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
