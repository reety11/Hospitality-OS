"""Config-driven licensing register ingestion helpers."""

from ingest.pubs.licensing.csv_ingest import download_csv_rows, parse_csv_text
from ingest.pubs.licensing.normalize import (
    NormalizedLicenceRecord,
    normalize_licensing_row,
    normalize_licensing_rows,
)
from ingest.pubs.licensing.source_config import (
    DEFAULT_LICENSING_SOURCES_CONFIG_PATH,
    LicensingSourceConfig,
    load_licensing_sources,
)

__all__ = [
    "DEFAULT_LICENSING_SOURCES_CONFIG_PATH",
    "LicensingSourceConfig",
    "NormalizedLicenceRecord",
    "download_csv_rows",
    "load_licensing_sources",
    "normalize_licensing_row",
    "normalize_licensing_rows",
    "parse_csv_text",
]
