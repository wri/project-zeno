"""A VIIRS fire alerts record in the dataset catalog for the length of a
test. Temporary: the catalog has no VIIRS entry until the VIIRS layer
(PZB-1754) adds it, and this goes with it."""

from contextlib import contextmanager

from src.agent.datasets.config import DATASETS
from src.agent.datasets.handlers.analytics_handler import (
    VIIRS_FIRE_ALERTS_RECORD,
)

VIIRS_CATALOG_RECORD = {
    **VIIRS_FIRE_ALERTS_RECORD,
    "start_date": "2025-01-01",
    "tile_url": "https://tiles.test/viirs/{z}/{x}/{y}.png",
    "context_layers": [],
    "parameters": None,
}


@contextmanager
def viirs_in_catalog():
    DATASETS.append(VIIRS_CATALOG_RECORD)
    try:
        yield
    finally:
        DATASETS.remove(VIIRS_CATALOG_RECORD)
