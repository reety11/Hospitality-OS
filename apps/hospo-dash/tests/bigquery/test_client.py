"""Tests for BigQuery client factory."""

import sys
import types
from pathlib import Path
from unittest.mock import Mock, patch

import pytest


# Create a fake 'bigquery_test_client' package namespace so sibling imports work
_api_metrics_path = Path(__file__).resolve().parent.parent.parent / "services" / "api-metrics" / "app"
bigquery_pkg = types.ModuleType("bigquery_test_client")
bigquery_pkg.__path__ = [str(_api_metrics_path / "bigquery")]
bigquery_pkg.__file__ = str(_api_metrics_path / "bigquery" / "__init__.py")
sys.modules["bigquery"] = bigquery_pkg

# Now we can import the modules
from bigquery.config import BigQueryConfig
from bigquery.client import (
    BigQueryClientFactory,
    BigQueryConnectionError,
    get_bigquery_client,
    _get_factory,
    _factory,
)


class TestBigQueryClientFactory:
    """Tests for BigQueryClientFactory class."""

    def test_init_with_config(self) -> None:
        """Factory initializes with provided config."""
        config = BigQueryConfig(project_id="test-project")
        factory = BigQueryClientFactory(config=config)
        assert factory._config == config
        assert factory._client is None

    def test_init_without_config(self) -> None:
        """Factory initializes without config (loads from env)."""
        factory = BigQueryClientFactory()
        assert factory._config is None
        assert factory._client is None

    def test_lazy_initialization(self) -> None:
        """Client is not created until get_client() is called."""
        config = BigQueryConfig(project_id="test-project")
        factory = BigQueryClientFactory(config=config)
        assert factory._client is None
        # Still None after multiple calls
        assert factory._client is None

    @patch("bigquery.client.bigquery.Client")
    def test_get_client_creates_client(self, mock_client_class: Mock) -> None:
        """get_client() creates the client on first call."""
        mock_client_instance = Mock()
        mock_client_class.return_value = mock_client_instance

        config = BigQueryConfig(project_id="test-project")
        factory = BigQueryClientFactory(config=config)
        client = factory.get_client()

        assert client is mock_client_instance
        mock_client_class.assert_called_once_with(
            project="test-project",
            default_dataset="metrics",
        )

    @patch("bigquery.client.bigquery.Client")
    def test_get_client_caches_client(self, mock_client_class: Mock) -> None:
        """get_client() returns the same client on subsequent calls."""
        mock_client_instance = Mock()
        mock_client_class.return_value = mock_client_instance

        config = BigQueryConfig(project_id="test-project")
        factory = BigQueryClientFactory(config=config)

        client1 = factory.get_client()
        client2 = factory.get_client()

        assert client1 is client2
        assert mock_client_class.call_count == 1

    @patch("bigquery.client.bigquery.Client")
    def test_get_client_uses_config_settings(self, mock_client_class: Mock) -> None:
        """get_client() uses all config settings."""
        mock_client_instance = Mock()
        mock_client_class.return_value = mock_client_instance

        config = BigQueryConfig(
            project_id="custom-project",
            default_dataset="custom_dataset",
            timeout_ms=60000,
            retry_count=5,
        )
        factory = BigQueryClientFactory(config=config)

        factory.get_client()

        mock_client_class.assert_called_once_with(
            project="custom-project",
            default_dataset="custom_dataset",
        )

    @patch("bigquery.client.bigquery.Client")
    def test_reset_client_clears_cache(self, mock_client_class: Mock) -> None:
        """reset_client() clears the cached client."""
        mock_client_instance1 = Mock(name="client1")
        mock_client_instance2 = Mock(name="client2")
        mock_client_class.side_effect = [mock_client_instance1, mock_client_instance2]

        config = BigQueryConfig(project_id="test-project")
        factory = BigQueryClientFactory(config=config)

        client1 = factory.get_client()
        factory.reset_client()
        client2 = factory.get_client()

        # After reset, a new client should be created
        assert mock_client_class.call_count == 2
        assert client1 is mock_client_instance1
        assert client2 is mock_client_instance2

    @patch("bigquery.client.bigquery.Client")
    def test_connection_error_raises_custom_exception(
        self, mock_client_class: Mock
    ) -> None:
        """Connection errors are wrapped in BigQueryConnectionError."""
        mock_client_class.side_effect = Exception("Connection refused")

        config = BigQueryConfig(project_id="test-project")
        factory = BigQueryClientFactory(config=config)

        with pytest.raises(BigQueryConnectionError) as exc_info:
            factory.get_client()

        assert "Failed to create BigQuery client" in str(exc_info.value)
        assert exc_info.value.details is not None

    @patch("bigquery.client.bigquery.Client")
    def test_connection_error_includes_details(
        self, mock_client_class: Mock
    ) -> None:
        """Connection error includes project and dataset details."""
        mock_client_class.side_effect = Exception("Network error")

        config = BigQueryConfig(
            project_id="my-project",
            default_dataset="analytics",
        )
        factory = BigQueryClientFactory(config=config)

        with pytest.raises(BigQueryConnectionError) as exc_info:
            factory.get_client()

        assert "my-project" in exc_info.value.details
        assert "analytics" in exc_info.value.details


class TestGetBigQueryClientDependency:
    """Tests for get_bigquery_client as FastAPI dependency."""

    @patch("bigquery.client.bigquery.Client")
    def test_returns_client_instance(self, mock_client_class: Mock) -> None:
        """get_bigquery_client returns a bigquery.Client instance."""
        mock_client_instance = Mock()
        mock_client_class.return_value = mock_client_instance

        config = BigQueryConfig(project_id="test-project")
        client = get_bigquery_client(config=config)

        assert client is mock_client_instance

    @patch("bigquery.client.bigquery.Client")
    def test_creates_new_factory_with_config(
        self, mock_client_class: Mock
    ) -> None:
        """get_bigquery_client creates a new factory when config is provided."""
        mock_client_instance = Mock()
        mock_client_class.return_value = mock_client_instance

        config = BigQueryConfig(project_id="test-project")

        # Call with custom config
        client1 = get_bigquery_client(config=config)
        # Call again - should create new factory each time with custom config
        client2 = get_bigquery_client(config=config)

        # Each call creates a new factory with the custom config
        assert mock_client_class.call_count == 2
        assert client1 is mock_client_instance

    @patch("bigquery.client.bigquery.Client")
    def test_uses_module_singleton_without_config(
        self, mock_client_class: Mock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """get_bigquery_client uses module singleton when config is None."""
        mock_client_instance = Mock()
        mock_client_class.return_value = mock_client_instance

        monkeypatch.setenv("BQ_PROJECT_ID", "env-project")

        # Clear module-level factory to test singleton creation
        import bigquery.client as client_module
        client_module._factory = None

        # Call without config
        client1 = get_bigquery_client()
        # Call again - should reuse the same factory
        client2 = get_bigquery_client()

        # Singleton should be used
        assert client_module._factory is not None
        assert client1 is client2
        assert mock_client_class.call_count == 1


class TestBigQueryConnectionError:
    """Tests for BigQueryConnectionError exception."""

    def test_basic_exception(self) -> None:
        """Exception can be raised and caught."""
        with pytest.raises(BigQueryConnectionError):
            raise BigQueryConnectionError("Test error")

    def test_exception_with_details(self) -> None:
        """Exception stores details."""
        error = BigQueryConnectionError("Test error", details="Extra info")
        assert str(error) == "Test error"
        assert error.details == "Extra info"

    def test_exception_is_reraisable(self) -> None:
        """Exception can be raised and caught with different type."""
        with pytest.raises(BigQueryConnectionError) as exc_info:
            try:
                raise ValueError("Original error")
            except ValueError as e:
                raise BigQueryConnectionError("Wrapped", details="context") from e

        assert "Wrapped" in str(exc_info.value)
        assert exc_info.value.__cause__ is not None
