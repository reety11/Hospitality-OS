"""Configure PYTHONPATH for api-metrics tests."""
import sys
from pathlib import Path


def pytest_configure(config: "pytest.Config") -> None:
    """Add api-metrics/app to sys.path before tests run."""
    api_metrics_path = Path(__file__).parent.parent.parent / "services" / "api-metrics" / "app"
    if str(api_metrics_path) not in sys.path:
        sys.path.insert(0, str(api_metrics_path))
