import httpx
import pytest

from src.shared.analytics_aois import AnalyticsAois

BASE_URL = "https://analytics.test"


def fake_api(responses):
    """An analytics API answering each path with its response, recording the
    requests it gets."""
    requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        status, body = responses[request.url.path]
        return httpx.Response(status, json=body)

    return AnalyticsAois(
        BASE_URL, {}, transport=httpx.MockTransport(handle)
    ), requests


@pytest.mark.asyncio
async def test_search_results_are_in_zeno_sources_and_subtypes_best_first():
    aois, requests = fake_api(
        {
            "/v0/aois/search": (
                200,
                {
                    "data": [
                        {
                            "aoi_type": "admin",
                            "aoi_id": "BRA.14",
                            "name": "Pará",
                            "display_name": "Pará, Brazil",
                            "bbox": [-58.9, -9.8, -46.1, 2.6],
                        },
                        {
                            "aoi_type": "global",
                            "aoi_id": "global",
                            "name": "World",
                            "display_name": "World",
                        },
                        {
                            "aoi_type": "protected_area",
                            "aoi_id": "10802",
                            "name": "Tapajós",
                            "display_name": "Tapajós",
                            "bbox": [-55.4, -4.1, -54.8, -2.8],
                        },
                    ]
                },
            )
        }
    )

    found = await aois.search("Para", source="gadm", user_id="user-1", limit=5)

    assert found[
        ["source", "src_id", "subtype", "name", "leaf"]
    ].values.tolist() == [
        ["gadm", "BRA.14", "state-province", "Pará, Brazil", "Pará"],
        ["wdpa", "10802", "protected-area", "Tapajós", "Tapajós"],
    ]
    assert found.bbox[0] == [-58.9, -9.8, -46.1, 2.6]
    assert found.similarity_score.is_monotonic_decreasing
    assert dict(requests[0].url.params) == {
        "q": "Para",
        "type": "admin",
        "user_id": "user-1",
        "limit": "5",
    }


@pytest.mark.asyncio
async def test_admin_subregions_are_found_by_level_below_a_suffixed_parent():
    aois, requests = fake_api(
        {
            "/v0/aois/admin/BRA.14/subregions": (
                200,
                {
                    "data": [
                        {
                            "aoi_type": "admin",
                            "aoi_id": "BRA.14.1",
                            "name": "Abaetetuba",
                            "bbox": [-49.2, -2.0, -48.5, -1.5],
                        }
                    ],
                    "total": 1,
                    "next_offset": None,
                },
            )
        }
    )

    found = await aois.subregions(
        "district", "gadm", "BRA.14_1", row_limit=1001
    )

    assert found.to_dict(orient="records") == [
        {
            "name": "Abaetetuba",
            "subtype": "district-county",
            "gadm_id": "BRA.14.1",
            "source": "gadm",
            "src_id": "BRA.14.1",
            "bbox": [-49.2, -2.0, -48.5, -1.5],
        }
    ]
    assert requests[0].url.params["subregion_type"] == "admin_2"


@pytest.mark.asyncio
async def test_subregions_stop_at_the_row_limit():
    page = {
        "data": [
            {
                "aoi_type": "protected_area",
                "aoi_id": str(i),
                "name": f"Area {i}",
            }
            for i in range(51)
        ],
        "total": 400,
        "next_offset": 51,
    }
    aois, requests = fake_api({"/v0/aois/admin/BRA/subregions": (200, page)})

    found = await aois.subregions("wdpa", "gadm", "BRA", row_limit=51)

    assert len(found) == 51
    assert len(requests) == 1
    assert requests[0].url.params["limit"] == "51"


@pytest.mark.asyncio
async def test_subregions_the_api_cannot_list_are_empty():
    aois, _ = fake_api(
        {
            "/v0/aois/protected_area/10802/subregions": (
                422,
                {
                    "detail": "Admin subregions can only be listed for admin areas"
                },
            )
        }
    )

    found = await aois.subregions("state", "wdpa", "10802", row_limit=1001)

    assert found.empty


@pytest.mark.asyncio
async def test_countries_are_every_country_of_the_world():
    aois, requests = fake_api(
        {
            "/v0/aois/global/global/subregions": (
                200,
                {
                    "data": [
                        {
                            "aoi_type": "admin",
                            "aoi_id": "BRA",
                            "name": "Brazil",
                        }
                    ],
                    "total": 1,
                    "next_offset": None,
                },
            )
        }
    )

    found = await aois.countries()

    assert found[["source", "src_id", "subtype"]].values.tolist() == [
        ["gadm", "BRA", "country"]
    ]
    assert requests[0].url.params["subregion_type"] == "admin"
