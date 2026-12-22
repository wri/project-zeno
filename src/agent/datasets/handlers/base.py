"""
Base classes and shared components for data handlers.

This module contains the abstract base classes and shared utilities
that are used by both the orchestrator and individual handlers,
preventing circular imports.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class DataPullResult(BaseModel):
    """Result of a data pull operation"""

    success: bool
    data: Any
    message: str
    data_points_count: int = 0
    analytics_api_url: Optional[str] = None
    # The canopy cover threshold (percent) the request sent; None for a
    # dataset that takes none, and for a pull that sent no request.
    canopy_cover: Optional[int] = None
    # True when the pull failed because of the request itself (for example an
    # area too small to hold a pixel), so repeating it gives the same failure.
    permanent_failure: bool = False


class DataSourceHandler(ABC):
    """Abstract base class for data source handlers"""

    @abstractmethod
    def can_handle(self, dataset: Any) -> bool:
        """Check if this handler can process the given dataset"""
        pass

    @abstractmethod
    async def pull_data(
        self,
        query: str,
        dataset: Dict,
        start_date: str,
        end_date: str,
        change_over_time_query: bool,
        aois: List[Dict],
    ) -> DataPullResult:
        """Pull data from the source"""
        pass
