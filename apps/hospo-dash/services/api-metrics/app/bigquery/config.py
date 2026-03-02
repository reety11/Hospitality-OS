"""BigQuery configuration management."""

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class BigQueryConfig(BaseSettings):
    """BigQuery settings for the API metrics service.

    Loads configuration from environment variables with sensible defaults.
    Required fields are validated at instantiation.
    """

    model_config = SettingsConfigDict(
        env_prefix="BQ_",
        env_file=".env",
        extra="ignore",
    )

    project_id: str = Field(
        description="GCP project ID for BigQuery",
    )

    default_dataset: str = Field(
        default="metrics",
        description="Default BigQuery dataset for metrics queries",
    )

    timeout_ms: int = Field(
        default=30000,
        ge=1000,
        le=600000,
        description="Query timeout in milliseconds",
    )

    retry_count: int = Field(
        default=3,
        ge=0,
        le=10,
        description="Number of retries for failed queries",
    )

    @field_validator("project_id")
    @classmethod
    def validate_project_id(cls, v: str) -> str:
        """Ensure project_id is not empty and stripped."""
        if not v or not v.strip():
            raise ValueError("project_id must not be empty")
        return v.strip()
