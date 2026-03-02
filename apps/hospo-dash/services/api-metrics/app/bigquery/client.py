"""BigQuery client factory with dependency injection support."""

from typing import Optional

from fastapi import Depends

from google.cloud import bigquery

from bigquery.config import BigQueryConfig


class BigQueryConnectionError(Exception):
    """Raised when a connection to BigQuery fails."""

    def __init__(self, message: str, details: Optional[str] = None) -> None:
        super().__init__(message)
        self.details = details


class BigQueryClientFactory:
    """Factory for creating BigQuery client instances with lazy initialization.

    This factory implements lazy initialization - the BigQuery client is only
    created when first requested, and the same instance is reused for subsequent
    requests within the same process.

    Example:
        >>> factory = BigQueryClientFactory()
        >>> client = factory.get_client()
        >>> query_job = client.query("SELECT 1")
    """

    def __init__(self, config: Optional[BigQueryConfig] = None) -> None:
        """Initialize the factory with optional configuration.

        Args:
            config: Optional BigQueryConfig instance. If not provided,
                   environment variables will be used.
        """
        self._config = config
        self._client: Optional[bigquery.Client] = None

    def _create_client(self) -> bigquery.Client:
        """Create a new BigQuery client instance.

        Returns:
            Configured BigQuery client instance.

        Raises:
            BigQueryConnectionError: If client creation fails.
        """
        config = self._config or BigQueryConfig()
        try:
            client = bigquery.Client(
                project=config.project_id,
                default_dataset=config.default_dataset,
            )
            return client
        except Exception as e:
            raise BigQueryConnectionError(
                f"Failed to create BigQuery client: {e}",
                details=f"Project: {config.project_id}, Dataset: {config.default_dataset}",
            ) from e

    def get_client(self) -> bigquery.Client:
        """Get or create a BigQuery client instance.

        Uses lazy initialization - the client is created on first call
        and cached for subsequent calls.

        Returns:
            BigQuery client instance ready for queries.

        Raises:
            BigQueryConnectionError: If client creation fails.
        """
        if self._client is None:
            self._client = self._create_client()
        return self._client

    def reset_client(self) -> None:
        """Reset the cached client instance.

        This forces a new client to be created on the next get_client() call.
        Useful for testing or when configuration changes.
        """
        self._client = None


# Module-level singleton factory instance
_factory: Optional[BigQueryClientFactory] = None


def _get_factory() -> BigQueryClientFactory:
    """Get or create the module-level BigQueryClientFactory instance.

    This ensures the same factory (and thus client) is reused across
    the application lifecycle.

    Returns:
        BigQueryClientFactory instance.
    """
    global _factory
    if _factory is None:
        _factory = BigQueryClientFactory()
    return _factory


def get_bigquery_client(
    config: Optional[BigQueryConfig] = None,
) -> bigquery.Client:
    """Get a BigQuery client as a FastAPI dependency.

    This function is designed to be used with FastAPI's Depends() for
    dependency injection. It creates a client lazily and caches it
    for the lifetime of the application.

    Note: When a config is provided, it creates a new factory with that
    config. When config is None, uses environment variables.

    Args:
        config: Optional BigQueryConfig instance. If not provided, loads from
                environment variables.

    Returns:
        BigQuery client instance.

    Raises:
        BigQueryConnectionError: If client creation fails.

    Example:
        >>> from fastapi import APIRouter, Depends
        >>> from bigquery.client import get_bigquery_client
        >>>
        >>> router = APIRouter()
        >>>
        >>> @router.get("/metrics")
        >>> async def get_metrics(
        ...     client: bigquery.Client = Depends(get_bigquery_client)
        >>> ) -> dict:
        ...     # Use client for queries
        ...     return {"status": "ok"}
    """
    if config is not None:
        # Create a new factory with the provided config
        factory = BigQueryClientFactory(config=config)
    else:
        # Use the module-level singleton factory
        factory = _get_factory()
    return factory.get_client()
