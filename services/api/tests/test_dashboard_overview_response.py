from datetime import date

import pytest
from pydantic import ValidationError

from hospo_dash_api.app import DashboardOverviewResponse


def test_dashboard_overview_response_has_expected_fields() -> None:
    """Test that DashboardOverviewResponse has all required fields."""
    response = DashboardOverviewResponse(
        business_date=date(2024, 1, 15),
        net_sales=1234.56,
        gross_sales=1500.00,
        total_checks=42,
        avg_check_value=29.39,
        booked_covers=100,
    )

    assert response.business_date == date(2024, 1, 15)
    assert response.net_sales == 1234.56
    assert response.gross_sales == 1500.00
    assert response.total_checks == 42
    assert response.avg_check_value == 29.39
    assert response.booked_covers == 100


def test_dashboard_overview_response_all_fields_required() -> None:
    """Test that all fields are required."""
    with pytest.raises(ValidationError):
        DashboardOverviewResponse()  # type: ignore

    with pytest.raises(ValidationError):
        DashboardOverviewResponse(business_date=date(2024, 1, 15))  # type: ignore


def test_dashboard_overview_response_field_types() -> None:
    """Test that fields have correct types."""
    response = DashboardOverviewResponse(
        business_date=date(2024, 1, 15),
        net_sales=0.0,
        gross_sales=0.0,
        total_checks=0,
        avg_check_value=0.0,
        booked_covers=0,
    )

    assert isinstance(response.business_date, date)
    assert isinstance(response.net_sales, float)
    assert isinstance(response.gross_sales, float)
    assert isinstance(response.total_checks, int)
    assert isinstance(response.avg_check_value, float)
    assert isinstance(response.booked_covers, int)
