import pytest

from src.api.services import dashboard_alerts


@pytest.fixture
def clear_latest_alert_date_cache():
    """Clear the cached latest alert dates before and after the test, so a
    date one test reads never leaks into another."""
    dashboard_alerts._latest_alert_date_cache.clear()
    yield
    dashboard_alerts._latest_alert_date_cache.clear()
