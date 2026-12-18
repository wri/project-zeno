"""A refused imagery request: no contradicting Planet prefix, and no stale
imagery left in state. The real Sentinel-2 provider runs; it does no I/O."""

import pytest

from src.agent.tools.show_imagery import show_imagery
from src.agent.tools.show_planet_imagery import (
    PLANET_PROVIDER,
    show_planet_imagery,
)

# Mato Grosso: about 1.4 million km², far over the imagery area limit.
LARGE_AREA = {
    "aoi_selection": {
        "name": "Mato Grosso",
        "aois": [
            {
                "name": "Mato Grosso",
                "source": "gadm",
                "src_id": "BRA.12_1",
                "bbox": [-61.63, -18.04, -50.22, -7.35],
            }
        ],
    },
    # The imagery of an earlier call, for another area.
    "imagery": {"provider": "sentinel-2", "mosaic_id": "earlier-area"},
}


def _message(command):
    return command.update["messages"][0].content


@pytest.mark.asyncio
async def test_planet_before_2020_for_a_large_area_is_a_plain_refusal():
    """Planet starts in September 2020, so the tool falls back to
    Sentinel-2, which refuses the area. The message must not say that
    Sentinel-2 is shown."""
    command = await show_planet_imagery.coroutine(
        state=LARGE_AREA, target_date="2019-03-15", tool_call_id="t1"
    )

    message = _message(command)
    assert "km²" in message
    assert "instead" not in message
    assert "Planet" not in message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool", "target_date"),
    [(show_imagery, "2025-06-15"), (show_planet_imagery, "2019-03-15")],
)
async def test_refusal_clears_the_previous_imagery(tool, target_date):
    command = await tool.coroutine(
        state=LARGE_AREA, target_date=target_date, tool_call_id="t1"
    )

    assert command.update["imagery"] is None


# Brazil: inside the Planet footprint, and far over the area limit.
BRAZIL = {
    "aoi_selection": {
        "name": "Brazil",
        "aois": [
            {
                "name": "Brazil",
                "source": "gadm",
                "src_id": "BRA",
                "bbox": [-73.99, -33.75, -28.85, 5.27],
            }
        ],
    },
}


@pytest.mark.asyncio
@pytest.mark.parametrize("target_date", [None, "2025-06-15"])
async def test_planet_refuses_a_large_area_inside_its_footprint(
    monkeypatch, target_date
):
    """A large area inside the Planet footprint gets the refusal, not a
    Planet layer. The Planet service is not asked."""

    async def fail_status():
        raise AssertionError("the Planet service must not be asked")

    monkeypatch.setattr(
        PLANET_PROVIDER, "service_status", fail_status, raising=True
    )
    command = await show_planet_imagery.coroutine(
        state=BRAZIL, target_date=target_date, tool_call_id="t1"
    )

    assert command.update["imagery"] is None
    message = _message(command)
    assert "Brazil" in message
    assert "km²" in message
    # The limit is the same for every provider, so the refusal names none.
    assert "Sentinel-2" not in message
    assert "Planet" not in message
