from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class CliArgs:
    command: str
    provider: str
    site_id: str
    start_date: date
    end_date: date
    mode: str = "frequent"
    dry_run: bool = False


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid date '{value}'. Expected YYYY-MM-DD."
        ) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ingest")

    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run ingestion for a provider.")
    seed_parser = subparsers.add_parser(
        "seed",
        help="Load fixture data into BigQuery raw tables for development.",
    )

    for subparser in (run_parser, seed_parser):
        subparser.add_argument(
            "--provider",
            required=True,
            choices=("toast", "opentable", "xero"),
            help="Data source provider.",
        )
        subparser.add_argument("--site-id", required=True, help="HospoDash site id.")
        subparser.add_argument(
            "--start-date",
            required=True,
            type=_parse_date,
            help="Start date (YYYY-MM-DD).",
        )
        subparser.add_argument(
            "--end-date",
            required=True,
            type=_parse_date,
            help="End date (YYYY-MM-DD).",
        )

    run_parser.add_argument(
        "--mode",
        default="frequent",
        choices=("frequent", "nightly"),
        help=(
            "Ingest mode. frequent=today only; nightly=backfill last N days "
            "(POS/reservations=7, finance=30)."
        ),
    )

    seed_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse fixtures and print planned inserts without calling BigQuery.",
    )
    return parser


def parse_args(argv: list[str] | None = None) -> CliArgs:
    parser = build_parser()
    namespace = parser.parse_args(argv)

    command = getattr(namespace, "command", None)
    if command not in ("run", "seed"):
        parser.error("command must be one of: run, seed")

    start_date: date = namespace.start_date
    end_date: date = namespace.end_date
    if end_date < start_date:
        parser.error("--end-date must be on/after --start-date")

    return CliArgs(
        command=str(command),
        provider=str(namespace.provider),
        site_id=str(namespace.site_id),
        start_date=start_date,
        end_date=end_date,
        mode=str(getattr(namespace, "mode", "frequent")),
        dry_run=bool(getattr(namespace, "dry_run", False)),
    )


def run(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.command == "seed":
        from ingest.seed import seed_demo_data

        seed_demo_data(
            provider=args.provider,
            site_id=args.site_id,
            start_date=args.start_date,
            end_date=args.end_date,
            dry_run=args.dry_run,
        )
        return 0

    # Provider implementations are intentionally stubbed in early stories.
    print(
        "ingest: stub run",
        f"provider={args.provider}",
        f"site_id={args.site_id}",
        f"start_date={args.start_date.isoformat()}",
        f"end_date={args.end_date.isoformat()}",
    )
    return 0


def main() -> None:
    raise SystemExit(run())
