from __future__ import annotations

import argparse
from dataclasses import dataclass
import os
from typing import Any, Callable, Mapping, Sequence

from ingest.bq import BigQueryEnv, read_bq_env
from ingest.pubs.bq_schema import ensure_pubs_tables
from ingest.pubs.jobs import (
    build_premises_canonical,
    build_premises_signals,
    compute_pub_rankings,
    enrich_companies,
    find_company_candidates,
    ingest_fhrs_pubs,
    ingest_licensing_registers,
    ingest_osm_pubs,
    match_companies,
)

STEP_ENSURE = "ensure"
STEP_OSM = "osm"
STEP_FHRS = "fhrs"
STEP_LICENSING = "licensing"
STEP_CANONICAL = "canonical"
STEP_SIGNALS = "signals"
STEP_COMPANIES = "companies"
STEP_RANKING = "ranking"

PIPELINE_STEP_ORDER: tuple[str, ...] = (
    STEP_ENSURE,
    STEP_OSM,
    STEP_FHRS,
    STEP_LICENSING,
    STEP_CANONICAL,
    STEP_SIGNALS,
    STEP_COMPANIES,
    STEP_RANKING,
)

StepRunner = Callable[[Mapping[str, str], BigQueryEnv, str], None]


@dataclass(frozen=True)
class PipelineRunResult:
    dataset_id: str
    bq_location: str
    enabled_steps: tuple[str, ...]
    executed_steps: tuple[str, ...]
    dry_run: bool


def _create_bq_client(project_id: str) -> Any:
    try:
        from google.cloud import bigquery  # type: ignore
    except Exception as exc:  # pragma: no cover
        raise SystemExit(
            "google-cloud-bigquery is required for pubs pipeline orchestration. "
            "Install it in your environment before running this job."
        ) from exc
    return bigquery.Client(project=project_id)


def _run_ensure_step(_env: Mapping[str, str], bq_env: BigQueryEnv, bq_location: str) -> None:
    client = _create_bq_client(project_id=bq_env.project_id)
    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"
    ensure_pubs_tables(client, dataset_id=dataset_id, bq_location=bq_location)


def _run_osm_step(env: Mapping[str, str], _bq_env: BigQueryEnv, _bq_location: str) -> None:
    ingest_osm_pubs.run_from_env(environ=env)


def _run_fhrs_step(env: Mapping[str, str], _bq_env: BigQueryEnv, _bq_location: str) -> None:
    ingest_fhrs_pubs.run_from_env(environ=env)


def _run_licensing_step(env: Mapping[str, str], _bq_env: BigQueryEnv, _bq_location: str) -> None:
    ingest_licensing_registers.run_from_env(environ=env)


def _run_canonical_step(env: Mapping[str, str], _bq_env: BigQueryEnv, _bq_location: str) -> None:
    build_premises_canonical.run_from_env(environ=env)


def _run_signals_step(env: Mapping[str, str], _bq_env: BigQueryEnv, _bq_location: str) -> None:
    build_premises_signals.run_from_env(environ=env)


def _run_companies_step(env: Mapping[str, str], _bq_env: BigQueryEnv, _bq_location: str) -> None:
    print("pubs pipeline companies start")
    print("pubs pipeline companies sub-step start sub_step=find_candidates")
    find_company_candidates.run_from_env(environ=env)
    print("pubs pipeline companies sub-step complete sub_step=find_candidates")

    print("pubs pipeline companies sub-step start sub_step=match")
    match_companies.run_from_env(environ=env)
    print("pubs pipeline companies sub-step complete sub_step=match")

    print("pubs pipeline companies sub-step start sub_step=enrich")
    enrich_companies.run_from_env(environ=env)
    print("pubs pipeline companies sub-step complete sub_step=enrich")
    print("pubs pipeline companies complete")


def _run_ranking_step(env: Mapping[str, str], _bq_env: BigQueryEnv, _bq_location: str) -> None:
    compute_pub_rankings.run_from_env(environ=env)


def _default_step_runners() -> dict[str, StepRunner]:
    return {
        STEP_ENSURE: _run_ensure_step,
        STEP_OSM: _run_osm_step,
        STEP_FHRS: _run_fhrs_step,
        STEP_LICENSING: _run_licensing_step,
        STEP_CANONICAL: _run_canonical_step,
        STEP_SIGNALS: _run_signals_step,
        STEP_COMPANIES: _run_companies_step,
        STEP_RANKING: _run_ranking_step,
    }


def _parse_pipeline_steps(raw_value: str | None) -> tuple[str, ...]:
    if raw_value is None:
        return PIPELINE_STEP_ORDER

    selected_steps: list[str] = []
    seen: set[str] = set()
    for token in raw_value.split(","):
        step = token.strip().lower()
        if not step:
            continue
        if step not in PIPELINE_STEP_ORDER:
            valid_steps = ",".join(PIPELINE_STEP_ORDER)
            raise ValueError(
                f"PUBS_PIPELINE_STEPS includes unknown step '{step}'. "
                f"Valid steps: {valid_steps}"
            )
        if step in seen:
            continue
        seen.add(step)
        selected_steps.append(step)

    if not selected_steps:
        raise ValueError("PUBS_PIPELINE_STEPS must include at least one valid step when set")
    return tuple(selected_steps)


def run_from_env(
    *,
    environ: Mapping[str, str] | None = None,
    dry_run: bool = False,
    step_runners: Mapping[str, StepRunner] | None = None,
) -> PipelineRunResult:
    env = os.environ if environ is None else environ
    bq_location = env.get("BQ_LOCATION")
    if not bq_location:
        raise SystemExit("BQ_LOCATION env var is required")

    try:
        enabled_steps = _parse_pipeline_steps(env.get("PUBS_PIPELINE_STEPS"))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    try:
        bq_env = read_bq_env(environ=dict(env))
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    dataset_id = f"{bq_env.project_id}.{bq_env.dataset_id}"
    print(
        "pubs pipeline configured",
        f"dataset={dataset_id}",
        f"location={bq_location}",
        f"steps={','.join(enabled_steps)}",
        f"dry_run={dry_run}",
    )

    if dry_run:
        for step in enabled_steps:
            print("pubs pipeline dry-run step", f"step={step}")
        return PipelineRunResult(
            dataset_id=dataset_id,
            bq_location=bq_location,
            enabled_steps=enabled_steps,
            executed_steps=(),
            dry_run=True,
        )

    runners = dict(step_runners) if step_runners is not None else _default_step_runners()
    executed_steps: list[str] = []
    for step in enabled_steps:
        runner = runners.get(step)
        if runner is None:
            raise SystemExit(f"No runner configured for pipeline step '{step}'")
        print("pubs pipeline step start", f"step={step}")
        runner(env, bq_env, bq_location)
        executed_steps.append(step)
        print("pubs pipeline step complete", f"step={step}")

    print(
        "pubs pipeline complete",
        f"steps={','.join(executed_steps)}",
        f"dataset={dataset_id}",
        f"location={bq_location}",
    )
    return PipelineRunResult(
        dataset_id=dataset_id,
        bq_location=bq_location,
        enabled_steps=enabled_steps,
        executed_steps=tuple(executed_steps),
        dry_run=False,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m ingest.pubs.jobs.run_pubs_pipeline",
        description="Run the pubs pipeline in order.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate config and print planned steps without executing jobs.",
    )
    return parser


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    return build_parser().parse_args(argv)


def run(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> PipelineRunResult:
    args = parse_args(argv)
    return run_from_env(environ=environ, dry_run=bool(args.dry_run))


def main() -> None:
    run()


if __name__ == "__main__":  # pragma: no cover
    main()
