"""Where the geocoder finds AOIs, as the agent settings choose."""

import os

from src.agent.config import AgentSettings
from src.agent.datasets.handlers.analytics_handler import analytics_api_headers
from src.shared.analytics_aois import AnalyticsAois


def aois_from_analytics_api() -> bool:
    return AgentSettings.aoi_catalog == "analytics"


def analytics_aois() -> AnalyticsAois:
    base_url = os.getenv(
        "ANALYTICS_API_BASE_URL", "https://analytics.globalnaturewatch.org"
    )
    return AnalyticsAois(base_url, analytics_api_headers())
