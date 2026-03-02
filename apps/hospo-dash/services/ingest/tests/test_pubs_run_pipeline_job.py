from __future__ import annotations

from typing import Mapping

import pytest

from ingest.bq import BigQueryEnv
from ingest.pubs.jobs import run_pubs_pipeline


def test_parse_pipeline_steps_defaults_to_full_order() -> None:
    assert run_pubs_pipeline._parse_pipeline_steps(None) == run_pubs_pipeline.PIPELINE_STEP_ORDER


def test_parse_pipeline_steps_supports_subset_with_deduplication() -> None:
    parsed_steps = run_pubs_pipeline._parse_pipeline_steps(" osm, fhrs,companies,ranking,osm ")
    assert parsed_steps == ("osm", "fhrs", "companies", "ranking")


def test_parse_pipeline_steps_rejects_unknown_step() -> None:
    with pytest.raises(ValueError, match="unknown step 'bogus'"):
        run_pubs_pipeline._parse_pipeline_steps("osm,bogus")


def test_run_from_env_executes_selected_steps_in_order() -> None:
    calls: list[str] = []

    def _runner(name: str) -> run_pubs_pipeline.StepRunner:
        def _inner(_env: Mapping[str, str], _bq_env: BigQueryEnv, _bq_location: str) -> None:
            calls.append(name)

        return _inner

    result = run_pubs_pipeline.run_from_env(
        environ={
            "BQ_PROJECT": "proj",
            "BQ_DATASET": "raw",
            "BQ_LOCATION": "EU",
            "PUBS_PIPELINE_STEPS": "ensure,osm,companies,ranking",
        },
        step_runners={
            "ensure": _runner("ensure"),
            "osm": _runner("osm"),
            "fhrs": _runner("fhrs"),
            "licensing": _runner("licensing"),
            "canonical": _runner("canonical"),
            "signals": _runner("signals"),
            "companies": _runner("companies"),
            "ranking": _runner("ranking"),
        },
    )

    assert result.dataset_id == "proj.raw"
    assert result.bq_location == "EU"
    assert result.enabled_steps == ("ensure", "osm", "companies", "ranking")
    assert result.executed_steps == ("ensure", "osm", "companies", "ranking")
    assert result.dry_run is False
    assert calls == ["ensure", "osm", "companies", "ranking"]


def test_run_from_env_dry_run_validates_without_executing_steps() -> None:
    calls: list[str] = []

    def _runner(_env: Mapping[str, str], _bq_env: BigQueryEnv, _bq_location: str) -> None:
        calls.append("called")

    result = run_pubs_pipeline.run_from_env(
        environ={
            "BQ_PROJECT": "proj",
            "BQ_DATASET": "raw",
            "BQ_LOCATION": "EU",
            "PUBS_PIPELINE_STEPS": "osm,fhrs,ranking",
        },
        dry_run=True,
        step_runners={
            "ensure": _runner,
            "osm": _runner,
            "fhrs": _runner,
            "licensing": _runner,
            "canonical": _runner,
            "signals": _runner,
            "companies": _runner,
            "ranking": _runner,
        },
    )

    assert result.dataset_id == "proj.raw"
    assert result.enabled_steps == ("osm", "fhrs", "ranking")
    assert result.executed_steps == ()
    assert result.dry_run is True
    assert calls == []


def test_run_from_env_companies_step_runs_sub_steps_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def _fake_find(*, environ: Mapping[str, str] | None = None) -> object:
        assert environ is not None
        calls.append("find")
        return object()

    def _fake_match(*, environ: Mapping[str, str] | None = None) -> object:
        assert environ is not None
        calls.append("match")
        return object()

    def _fake_enrich(*, environ: Mapping[str, str] | None = None) -> object:
        assert environ is not None
        calls.append("enrich")
        return object()

    monkeypatch.setattr(run_pubs_pipeline.find_company_candidates, "run_from_env", _fake_find)
    monkeypatch.setattr(run_pubs_pipeline.match_companies, "run_from_env", _fake_match)
    monkeypatch.setattr(run_pubs_pipeline.enrich_companies, "run_from_env", _fake_enrich)

    result = run_pubs_pipeline.run_from_env(
        environ={
            "BQ_PROJECT": "proj",
            "BQ_DATASET": "raw",
            "BQ_LOCATION": "EU",
            "PUBS_PIPELINE_STEPS": "companies",
        }
    )

    assert result.executed_steps == ("companies",)
    assert calls == ["find", "match", "enrich"]


def test_run_from_env_requires_bq_location() -> None:
    with pytest.raises(SystemExit, match="BQ_LOCATION env var is required"):
        run_pubs_pipeline.run_from_env(
            environ={
                "BQ_PROJECT": "proj",
                "BQ_DATASET": "raw",
            }
        )
