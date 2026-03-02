"""Tests for BigQueryConfig."""

import os
from unittest.mock import patch

from bigquery.config import BigQueryConfig

import pytest
from pydantic import ValidationError


class TestBigQueryConfig:
    """Tests for BigQueryConfig class."""

    def test_default_values(self) -> None:
        """Test that default values are applied when env vars are not set."""
        with patch.dict(os.environ, {"BQ_PROJECT_ID": "test-project"}, clear=False):
            # Clear other BQ_ env vars to test defaults
            with patch.dict(os.environ, {"BQ_DEFAULT_DATASET": "", "BQ_TIMEOUT_MS": "", "BQ_RETRY_COUNT": ""}, clear=False):
                env_to_clear = ["BQ_DEFAULT_DATASET", "BQ_TIMEOUT_MS", "BQ_RETRY_COUNT"]
                original_values = {k: os.environ.get(k) for k in env_to_clear}
                try:
                    for k in env_to_clear:
                        if k in os.environ:
                            del os.environ[k]
                    config = BigQueryConfig()
                finally:
                    for k, v in original_values.items():
                        if v is not None:
                            os.environ[k] = v
                        elif k in os.environ:
                            del os.environ[k]

        assert config.project_id == "test-project"
        assert config.default_dataset == "metrics"
        assert config.timeout_ms == 30000
        assert config.retry_count == 3

    def test_custom_values_from_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that custom values are loaded from environment variables."""
        monkeypatch.setenv("BQ_PROJECT_ID", "my-gcp-project")
        monkeypatch.setenv("BQ_DEFAULT_DATASET", "custom_dataset")
        monkeypatch.setenv("BQ_TIMEOUT_MS", "60000")
        monkeypatch.setenv("BQ_RETRY_COUNT", "5")

        config = BigQueryConfig()

        assert config.project_id == "my-gcp-project"
        assert config.default_dataset == "custom_dataset"
        assert config.timeout_ms == 60000
        assert config.retry_count == 5

    def test_project_id_required(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that project_id is required and cannot be empty."""
        monkeypatch.delenv("BQ_PROJECT_ID", raising=False)

        with pytest.raises(ValidationError) as exc_info:
            BigQueryConfig()

        assert "project_id" in str(exc_info.value)

    def test_project_id_strips_whitespace(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that project_id whitespace is stripped."""
        monkeypatch.setenv("BQ_PROJECT_ID", "  test-project  ")

        config = BigQueryConfig()

        assert config.project_id == "test-project"

    def test_timeout_ms_range_validation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that timeout_ms must be between 1000 and 600000."""
        monkeypatch.setenv("BQ_PROJECT_ID", "test-project")
        monkeypatch.setenv("BQ_TIMEOUT_MS", "500")  # Below minimum

        with pytest.raises(ValidationError) as exc_info:
            BigQueryConfig()

        assert "timeout_ms" in str(exc_info.value)

    def test_retry_count_range_validation(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that retry_count must be between 0 and 10."""
        monkeypatch.setenv("BQ_PROJECT_ID", "test-project")
        monkeypatch.setenv("BQ_RETRY_COUNT", "15")  # Above maximum

        with pytest.raises(ValidationError) as exc_info:
            BigQueryConfig()

        assert "retry_count" in str(exc_info.value)

    def test_retry_count_zero_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that retry_count of 0 is allowed."""
        monkeypatch.setenv("BQ_PROJECT_ID", "test-project")
        monkeypatch.setenv("BQ_RETRY_COUNT", "0")

        config = BigQueryConfig()

        assert config.retry_count == 0

    def test_env_prefix_applied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Test that BQ_ prefix is correctly applied."""
        # Non-prefixed vars should not be read
        monkeypatch.setenv("PROJECT_ID", "should-be-ignored")
        monkeypatch.setenv("BQ_PROJECT_ID", "correct-project")

        config = BigQueryConfig()

        assert config.project_id == "correct-project"
