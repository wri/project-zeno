"""``resolve_aois`` over the real ``aois`` and ``custom_areas`` tables: the
AOI ids that the model copies between tools resolve to areas, and a custom
area resolves only for its owner."""

import pytest

from src.agent.selection_refs import SelectionRefError, resolve_aois
from src.shared.request_context import bound_user_id
from tests.conftest import seed_reference_aoi

AUTH = {"Authorization": "Bearer abc123"}
_USER_ID = "test-user-wri"

_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [[10.0, 10.0], [10.0, 11.0], [11.0, 11.0], [11.0, 10.0], [10.0, 10.0]]
    ],
}


@pytest.mark.asyncio
async def test_aoi_ids_resolve_in_their_order():
    await seed_reference_aoi("gadm", "BRA.14_1", "Pará", "state-province")
    await seed_reference_aoi("wdpa", "555", "Some park", "protected-area")

    aois = await resolve_aois(["wdpa:555", "gadm:BRA.14_1"])

    assert [(a["source"], a["src_id"], a["name"]) for a in aois] == [
        ("wdpa", "555", "Some park"),
        ("gadm", "BRA.14_1", "Pará"),
    ]
    assert aois[1]["subtype"] == "state-province"
    assert len(aois[1]["bbox"]) == 4


@pytest.mark.asyncio
async def test_an_unknown_aoi_id_names_itself():
    await seed_reference_aoi("gadm", "BRA.14_1", "Pará", "state-province")

    with pytest.raises(SelectionRefError, match="gadm:NOPE"):
        await resolve_aois(["gadm:BRA.14_1", "gadm:NOPE"])


async def _custom_area(client) -> str:
    res = await client.post(
        "/api/custom_areas",
        json={"name": "Drawn Area", "geometries": [_POLYGON]},
        headers=AUTH,
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


@pytest.mark.asyncio
async def test_a_custom_area_resolves_for_its_owner(auth_override, client):
    auth_override(_USER_ID)
    area_id = await _custom_area(client)

    with bound_user_id(_USER_ID):
        [aoi] = await resolve_aois([f"custom:{area_id}"])

    assert aoi["name"] == "Drawn Area"


@pytest.mark.asyncio
async def test_a_custom_area_of_another_user_is_unknown(auth_override, client):
    auth_override(_USER_ID)
    area_id = await _custom_area(client)

    with bound_user_id("someone-else"), pytest.raises(SelectionRefError):
        await resolve_aois([f"custom:{area_id}"])
