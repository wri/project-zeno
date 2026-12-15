"""Tests for the /api/layers registry and resolve endpoints."""

import pytest

from src.api.schemas import MAX_LAYER_REFS_PER_RESOLVE


@pytest.mark.asyncio
async def test_registry_needs_no_sign_in(client):
    response = await client.get("/api/layers")

    assert response.status_code == 200
    keys = [layer["key"] for layer in response.json()["layers"]]
    assert "tcl" in keys
    assert "primary-forest" in keys


@pytest.mark.asyncio
async def test_resolve_keeps_the_request_order_and_reports_failures(client):
    response = await client.post(
        "/api/layers/resolve",
        json={
            "layers": [
                {
                    "key": "tcl",
                    "params": {"canopy": 30, "years": [2018, 2022]},
                },
                {"key": "not-a-layer", "params": {}},
                {"key": "integrated-alerts"},
            ]
        },
    )

    assert response.status_code == 200
    layers = response.json()["layers"]
    assert [layer["key"] for layer in layers] == [
        "tcl",
        "not-a-layer",
        "integrated-alerts",
    ]
    assert [layer["resolved"] for layer in layers] == [True, False, True]
    assert layers[0]["layers"][0]["tile_url"].endswith(
        "&start_year=2018&end_year=2022"
    )
    assert layers[1]["reason"] == "unknown_key"


@pytest.mark.asyncio
async def test_resolve_refuses_too_many_references(client):
    response = await client.post(
        "/api/layers/resolve",
        json={"layers": [{"key": "tcl"}] * (MAX_LAYER_REFS_PER_RESOLVE + 1)},
    )

    assert response.status_code == 422
