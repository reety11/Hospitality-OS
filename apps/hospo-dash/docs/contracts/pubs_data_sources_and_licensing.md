# Pubs data sources and licensing notes

This note documents data sources used by the pubs lead engine and operator responsibilities.
It is operational guidance, not legal advice.

## Scope

- Intended use: personal/internal pub-acquisition lead generation.
- Do not assume rights for public redistribution or commercial resale.
- Re-check each source's published terms before production use.

## Sources

| Source | What we use it for | Usage constraints to respect |
| --- | --- | --- |
| OpenStreetMap (OSM) | Premises discovery, location metadata, map context. | Follow OSM/ODbL attribution requirements; if sharing derived databases publicly, verify share-alike obligations. |
| FHRS (Food Hygiene Rating Scheme) | Venue hygiene signals and corroborating venue identity attributes. | Use under the publisher's open-data terms and keep source attribution with downstream displays/exports. |
| Borough licensing registers | Premises licence evidence, operator/entity hints, and status signals. | Terms vary by borough; check each register's reuse policy and preserve required attribution/notices. |
| Companies House | Company identity matching (name/number/status) for operator/owner resolution. | Follow Companies House API/data terms, rate limits, and attribution requirements for reused data. |

## OSM map attribution (UI requirement)

If the web UI displays OSM map tiles or OSM-derived features, include visible attribution such as:

`Map data © OpenStreetMap contributors`

Link attribution text to <https://www.openstreetmap.org/copyright>.

