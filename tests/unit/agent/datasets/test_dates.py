from datetime import date

import pytest

from src.agent.datasets import dates
from src.agent.datasets.dates import revise_date_range

TODAY = date(2026, 12, 14)
ROLLING = {"dataset_id": 99, "dataset_name": "Rolling", "rolling_days": 365}


class _Today(date):
    @classmethod
    def today(cls):
        return TODAY


@pytest.fixture
def catalog(monkeypatch):
    monkeypatch.setattr(dates, "date", _Today)

    def use(*records):
        monkeypatch.setattr(dates, "DATASETS", list(records))

    return use


@pytest.mark.asyncio
async def test_a_rolling_dataset_starts_no_earlier_than_its_window(catalog):
    catalog(ROLLING)

    start, end, clamped = await revise_date_range(
        "2024-01-01", "2026-12-13", 99
    )

    assert (start, end, clamped) == ("2025-12-15", "2026-12-13", True)


@pytest.mark.asyncio
async def test_a_period_inside_the_rolling_window_is_kept(catalog):
    catalog(ROLLING)

    assert await revise_date_range("2026-12-01", "2026-12-13", 99) == (
        "2026-12-01",
        "2026-12-13",
        False,
    )


@pytest.mark.asyncio
async def test_a_dataset_without_a_start_date_or_window_is_refused(catalog):
    catalog({"dataset_id": 99, "dataset_name": "Undated"})

    with pytest.raises(ValueError, match="start_date or rolling_days"):
        await revise_date_range("2026-12-01", "2026-12-13", 99)
