"""Unit tests for the dashboard request schemas.

The widget-config rules these check are the API's contract with the frontend:
map widgets must carry a renderable layer snapshot, text widgets a markdown
body, and the MVP allows exactly one AOI per dashboard.
"""

import pytest
from pydantic import ValidationError

from src.api.schemas import (
    DashboardCreateRequest,
    DashboardUpdateRequest,
    DashboardWidgetCreateRequest,
    DashboardWidgetUpdateRequest,
)

AOI = {
    "source": "gadm",
    "src_id": "BRA.16_1",
    "subtype": "state-province",
    "name": "Paraná",
}

DATASET_SNAPSHOT = {
    "dataset_id": 4,
    "dataset_name": "Tree cover loss",
    "tile_url": "https://tiles.example.com/tcl/{z}/{x}/{y}.png",
    "start_date": "2024-01-01",
    "end_date": "2024-12-31",
}

IMAGERY_SNAPSHOT = {
    "tile_url": "https://tiles.example.com/mosaic/{z}/{x}/{y}.png",
    "mosaic_id": "abc123",
    "target_date": "2024-06-01",
}

ALERTS_CONFIG = {
    "alerts": {"aoi": AOI, "days": 30},
    "dataset": {
        **DATASET_SNAPSHOT,
        "dataset_id": 11,
        "dataset_name": "Integrated alerts",
    },
}


class TestDashboardCreateRequest:
    def test_single_aoi_accepted(self):
        body = DashboardCreateRequest(aois=[AOI])
        assert body.aois[0].name == "Paraná"
        assert body.name is None
        assert body.description is None

    def test_zero_aois_rejected(self):
        with pytest.raises(ValidationError):
            DashboardCreateRequest(aois=[])

    def test_two_aois_rejected_mvp_single_area(self):
        with pytest.raises(ValidationError):
            DashboardCreateRequest(aois=[AOI, AOI])

    @pytest.mark.parametrize(
        "missing", ["source", "src_id", "subtype", "name"]
    )
    def test_aoi_reference_fields_required(self, missing):
        aoi = {k: v for k, v in AOI.items() if k != missing}
        with pytest.raises(ValidationError):
            DashboardCreateRequest(aois=[aoi])

    def test_name_and_description_carried(self):
        body = DashboardCreateRequest(
            name="My dashboard", description="Notes", aois=[AOI]
        )
        assert body.name == "My dashboard"
        assert body.description == "Notes"


class TestWidgetType:
    @pytest.mark.parametrize(
        "widget_type", ["insight", "map", "text", "alerts", "fire_alerts"]
    )
    def test_known_types_accepted(self, widget_type):
        config = {
            "insight": None,
            "map": {"dataset": DATASET_SNAPSHOT},
            "text": {"text": "# Hello"},
            "alerts": ALERTS_CONFIG,
            "fire_alerts": ALERTS_CONFIG,
        }[widget_type]
        body = DashboardWidgetCreateRequest(
            widget_type=widget_type, config=config
        )
        assert body.widget_type == widget_type

    @pytest.mark.parametrize("widget_type", ["chart", "", "Map", "iframe"])
    def test_unknown_types_rejected(self, widget_type):
        with pytest.raises(ValidationError, match="widget_type"):
            DashboardWidgetCreateRequest(widget_type=widget_type)


class TestInsightWidget:
    def test_config_optional(self):
        body = DashboardWidgetCreateRequest(widget_type="insight")
        assert body.config is None
        assert body.insight_id is None
        assert body.position is None

    def test_insight_id_parsed_as_uuid(self):
        body = DashboardWidgetCreateRequest(
            widget_type="insight",
            insight_id="7c9e6679-7425-40de-944b-e07fc1f90ae7",
        )
        assert str(body.insight_id) == "7c9e6679-7425-40de-944b-e07fc1f90ae7"

    def test_malformed_insight_id_rejected(self):
        with pytest.raises(ValidationError):
            DashboardWidgetCreateRequest(
                widget_type="insight", insight_id="not-a-uuid"
            )

    def test_presentation_config_passes_through(self):
        body = DashboardWidgetCreateRequest(
            widget_type="insight",
            config={"default_view": "chart", "title": "Custom"},
        )
        assert body.config == {"default_view": "chart", "title": "Custom"}


class TestMapWidgetConfig:
    def test_requires_config(self):
        with pytest.raises(ValidationError, match="dataset.*imagery"):
            DashboardWidgetCreateRequest(widget_type="map")

    def test_requires_a_layer_key(self):
        with pytest.raises(ValidationError, match="dataset.*imagery"):
            DashboardWidgetCreateRequest(
                widget_type="map", config={"default_view": "map"}
            )

    def test_dataset_and_imagery_together_rejected(self):
        with pytest.raises(ValidationError, match="exactly one"):
            DashboardWidgetCreateRequest(
                widget_type="map",
                config={
                    "dataset": DATASET_SNAPSHOT,
                    "imagery": IMAGERY_SNAPSHOT,
                },
            )

    @pytest.mark.parametrize("kind", ["dataset", "imagery"])
    def test_layer_must_be_a_dict(self, kind):
        with pytest.raises(ValidationError, match="tile_url"):
            DashboardWidgetCreateRequest(
                widget_type="map", config={kind: "https://tiles.example.com"}
            )

    @pytest.mark.parametrize("kind", ["dataset", "imagery"])
    def test_layer_requires_tile_url(self, kind):
        with pytest.raises(ValidationError, match="tile_url"):
            DashboardWidgetCreateRequest(
                widget_type="map", config={kind: {"name": "no tiles here"}}
            )

    def test_valid_dataset_snapshot_accepted(self):
        body = DashboardWidgetCreateRequest(
            widget_type="map", config={"dataset": DATASET_SNAPSHOT}
        )
        assert body.config["dataset"]["tile_url"]

    def test_valid_imagery_snapshot_accepted(self):
        body = DashboardWidgetCreateRequest(
            widget_type="map", config={"imagery": IMAGERY_SNAPSHOT}
        )
        assert body.config["imagery"]["mosaic_id"] == "abc123"

    def test_sentinel2_imagery_needs_no_tile_url(self):
        body = DashboardWidgetCreateRequest(
            widget_type="map",
            config={"imagery": {"provider": "sentinel-2", "mosaic_id": "tok"}},
        )
        assert body.config["imagery"]["mosaic_id"] == "tok"

    def test_sentinel2_imagery_requires_mosaic_id(self):
        with pytest.raises(ValidationError, match="mosaic_id"):
            DashboardWidgetCreateRequest(
                widget_type="map",
                config={"imagery": {"provider": "sentinel-2"}},
            )

    def test_planet_imagery_requires_tile_url(self):
        with pytest.raises(ValidationError, match="tile_url"):
            DashboardWidgetCreateRequest(
                widget_type="map",
                config={"imagery": {"provider": "planet", "mosaic_id": "p"}},
            )

    def test_extra_config_keys_tolerated(self):
        # The snapshot shape may evolve without a schema change here — only
        # the discriminator and tile_url are load-bearing.
        body = DashboardWidgetCreateRequest(
            widget_type="map",
            config={
                "dataset": {**DATASET_SNAPSHOT, "future_key": 1},
                "viewport": {"bbox": [-54.6, -26.7, -48.0, -22.5], "zoom": 6},
                "title": "Loss layer",
            },
        )
        assert body.config["viewport"]["zoom"] == 6


class TestTextWidgetConfig:
    def test_requires_config(self):
        with pytest.raises(ValidationError, match="'text' string"):
            DashboardWidgetCreateRequest(widget_type="text")

    def test_requires_text_key(self):
        with pytest.raises(ValidationError, match="'text' string"):
            DashboardWidgetCreateRequest(
                widget_type="text", config={"markdown": "# Hello"}
            )

    @pytest.mark.parametrize("text", [None, 42, ["# Hello"], {"md": "x"}])
    def test_text_must_be_a_string(self, text):
        with pytest.raises(ValidationError, match="'text' string"):
            DashboardWidgetCreateRequest(
                widget_type="text", config={"text": text}
            )

    @pytest.mark.parametrize("source", ["template", "user"])
    def test_known_sources_accepted(self, source):
        body = DashboardWidgetCreateRequest(
            widget_type="text", config={"text": "# Note", "source": source}
        )
        assert body.config["source"] == source

    @pytest.mark.parametrize("source", ["agent", "ai", "", None, 42])
    def test_unknown_source_rejected(self, source):
        with pytest.raises(ValidationError, match="config.source"):
            DashboardWidgetCreateRequest(
                widget_type="text", config={"text": "# Note", "source": source}
            )

    def test_valid_text_widget_accepted(self):
        body = DashboardWidgetCreateRequest(
            widget_type="text", config={"text": "# Notes\nSome context."}
        )
        assert body.config["text"].startswith("# Notes")


class TestUpdateRequests:
    def test_dashboard_update_fields_optional(self):
        body = DashboardUpdateRequest()
        assert body.name is None
        assert body.description is None

    def test_widget_update_fields_optional(self):
        body = DashboardWidgetUpdateRequest()
        assert body.position is None
        assert body.config is None

    def test_widget_update_carries_position_and_config(self):
        body = DashboardWidgetUpdateRequest(
            position=3, config={"default_view": "table"}
        )
        assert body.position == 3
        assert body.config == {"default_view": "table"}


def _alerts(change: dict) -> dict:
    """ALERTS_CONFIG with `change` merged into its `alerts` block."""
    return {**ALERTS_CONFIG, "alerts": {**ALERTS_CONFIG["alerts"], **change}}


class TestAlertsWidgetConfig:
    def test_fire_alerts_widgets_need_the_same_area(self):
        with pytest.raises(ValidationError, match="config.alerts.aoi"):
            DashboardWidgetCreateRequest(
                widget_type="fire_alerts", config=_alerts({"aoi": None})
            )

    def test_valid_config_accepted(self):
        body = DashboardWidgetCreateRequest(
            widget_type="alerts", config=ALERTS_CONFIG
        )
        assert body.config["alerts"]["aoi"]["src_id"] == "BRA.16_1"

    @pytest.mark.parametrize(
        "config",
        [
            None,
            {"dataset": ALERTS_CONFIG["dataset"]},
            {**ALERTS_CONFIG, "alerts": "BRA.16_1"},
            _alerts({"aoi": None}),
            _alerts({"aoi": {**AOI, "src_id": ""}}),
            _alerts({"aoi": {k: v for k, v in AOI.items() if k != "subtype"}}),
            _alerts({"aoi": {**AOI, "source": 7}}),
        ],
        ids=[
            "no-config",
            "no-alerts",
            "alerts-not-a-dict",
            "no-aoi",
            "empty-src-id",
            "no-subtype",
            "source-not-a-string",
        ],
    )
    def test_requires_the_area(self, config):
        with pytest.raises(ValidationError, match="config.alerts.aoi"):
            DashboardWidgetCreateRequest(widget_type="alerts", config=config)

    @pytest.mark.parametrize("days", [None, 0, 366, "30", True, 7.5])
    def test_requires_days_from_1_to_365(self, days):
        config = _alerts({"days": days})
        with pytest.raises(ValidationError, match="config.alerts.days"):
            DashboardWidgetCreateRequest(widget_type="alerts", config=config)

    @pytest.mark.parametrize(
        "dataset",
        [None, "https://tiles.example.com", {"dataset_id": 11}],
        ids=["no-dataset", "not-a-dict", "no-tile-url"],
    )
    def test_requires_a_layer_with_a_tile_url(self, dataset):
        config = {**ALERTS_CONFIG, "dataset": dataset}
        with pytest.raises(ValidationError, match="tile_url"):
            DashboardWidgetCreateRequest(widget_type="alerts", config=config)

    def test_name_and_extra_keys_are_not_checked(self):
        aoi = {k: v for k, v in AOI.items() if k != "name"}
        config = {
            **_alerts({"aoi": aoi, "future_key": 1}),
            "size": "double",
            "title": "Alerts",
        }
        body = DashboardWidgetCreateRequest(
            widget_type="alerts", config=config
        )
        assert body.config["size"] == "double"
