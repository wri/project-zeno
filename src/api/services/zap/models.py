from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class ZapArea(BaseModel):
    name: str
    source: str
    src_id: str
    subtype: Optional[str] = None
    bbox: Optional[list[float]] = None


class ZapCurrent(BaseModel):
    """What the page shows now, as the frontend knows it. The planner
    starts from this state and changes only what the request names. The
    planner keeps no state: the frontend sets these fields from the steps
    that it ran (see "State on the frontend" in docs/zap-mode-plan.md).

    `page` selects the planner: None or "map" for the map, "dashboard" for
    the dashboard `dashboard_id`. On a dashboard, the dataset fields are
    the data of the last addition, so that "and a map of it" has data.

    `last_widget_ids` and `last_section_ids` are the ids of the widgets and
    the sections of the last dashboard edit, so that "move that" has a
    target.
    """

    dataset_id: Optional[int] = None
    area: Optional[ZapArea] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    context_layer: Optional[str] = None
    canopy_cover: Optional[int] = None
    page: Optional[Literal["map", "dashboard"]] = None
    dashboard_id: Optional[str] = None
    last_widget_ids: Optional[list[str]] = None
    last_section_ids: Optional[list[str]] = None


class ZapRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=500)
    current: ZapCurrent = Field(default_factory=ZapCurrent)


class ZapDecision(BaseModel):
    """One answer, for the plan panel and the eval.

    `source` tells which path gave the value: "decider" (an option of the
    decision model), "clairic" (a value of the extraction model) or "code"
    (a calendar rule on the time words).
    """

    question: str
    label: str
    probability: float
    source: Optional[Literal["decider", "clairic", "code"]] = None


class ZapAnalysis(BaseModel):
    dataset_id: int
    dataset_name: str
    area: ZapArea
    start_date: str
    end_date: str
    context_layer: Optional[str] = None
    canopy_cover: Optional[int] = None


# --- The args of the dashboard steps ----------------------------------------
# The contract is in docs/zap-mode-plan.md ("Dashboard step contract").


class ZapAoi(BaseModel):
    """An area as `POST /api/analyze` reads it (`AreaOfInterest`)."""

    source: str
    src_id: str
    subtype: str


class ZapAnalyzeBody(BaseModel):
    """The body of `POST /api/analyze` (`AnalyzeRequest`), with no
    `thread_id`."""

    aois: list[ZapAoi]
    dataset_id: int
    start_date: str
    end_date: str
    context_layer: Optional[str] = None
    canopy_cover: Optional[int] = None


class ZapWidgetBody(BaseModel):
    """The body of `POST /api/dashboards/{id}/widgets`
    (`DashboardWidgetCreateRequest`). For an insight widget, the frontend
    sets `insight_id` when the analysis job ends."""

    widget_type: Literal["insight", "map"]
    insight_id: Optional[str] = None
    config: dict[str, Any] = Field(default_factory=dict)


class ZapAddChartArgs(BaseModel):
    """`add_chart`: send `analyze` to `POST /api/analyze` and wait for the
    job. Then send `widget`, with the `insight_id` of the job, to
    `POST /api/dashboards/{dashboard_id}/widgets`."""

    dashboard_id: str
    dataset_name: str
    analyze: ZapAnalyzeBody
    widget: ZapWidgetBody


class ZapAddMapArgs(BaseModel):
    """`add_map`: send `widget` to
    `POST /api/dashboards/{dashboard_id}/widgets`. `widget.config.dataset`
    is the map layer snapshot of `widget_configs.dataset_config`."""

    dashboard_id: str
    dataset_name: str
    widget: ZapWidgetBody


class ZapAddTemplateArgs(BaseModel):
    """`add_template`: send `{"template": template, "args": args}` to
    `POST /api/dashboards/{dashboard_id}/sections/from-template`."""

    dashboard_id: str
    template: str
    args: dict[str, Any] = Field(default_factory=dict)


class ZapAddImageryArgs(BaseModel):
    """`add_imagery`: send `widget` to
    `POST /api/dashboards/{dashboard_id}/widgets`. `widget.config.imagery`
    holds the Sentinel-2 recipe token (`mosaic_id`); the browser searches
    and draws the scenes from it."""

    dashboard_id: str
    widget: ZapWidgetBody


class ZapPlacedWidgetBody(ZapWidgetBody):
    """`ZapWidgetBody` with the place of the widget: its position in its
    container and its section (None: the top level)."""

    position: Optional[int] = None
    section_id: Optional[str] = None


class ZapAddSectionArgs(BaseModel):
    """`add_section`: send `section` to
    `POST /api/dashboards/{dashboard_id}/sections`."""

    dashboard_id: str
    section: dict[str, Any]


class ZapMoveArgs(BaseModel):
    """`move`: send `patch` to
    `PATCH /api/dashboards/{dashboard_id}/widgets/{widget_id}`. `patch`
    always holds `section_id`; null moves the widget to the top level and
    must stay in the body. To undo the move, send `undo_patch` (the old
    section and position) to the same endpoint."""

    dashboard_id: str
    widget_id: str
    widget_label: str
    destination_label: str
    patch: dict[str, Any]
    undo_patch: dict[str, Any]


class ZapResizeArgs(BaseModel):
    """`resize`: send `patch` to
    `PATCH /api/dashboards/{dashboard_id}/widgets/{widget_id}`. The
    endpoint replaces the config, so `patch.config` is the full config of
    the widget with the new `size` ("single": half width, "double": full
    width)."""

    dashboard_id: str
    widget_id: str
    widget_label: str
    size: Literal["single", "double"]
    patch: dict[str, Any]
    # The old config of the widget, for undo.
    undo_patch: dict[str, Any]


class ZapRenameArgs(BaseModel):
    """`rename`: for `target_type` "dashboard", send `patch` to
    `PATCH /api/dashboards/{dashboard_id}`; for "section", to
    `PATCH /api/dashboards/{dashboard_id}/sections/{section_id}`. To undo
    the rename, send `undo_patch` (the old name) to the same endpoint."""

    dashboard_id: str
    target_type: Literal["dashboard", "section"]
    section_id: Optional[str] = None
    old_title: str
    title: str
    patch: dict[str, Any]
    undo_patch: dict[str, Any]


class ZapChangePeriodArgs(BaseModel):
    """`change_period`: add the widget again for a new period, and keep
    the old widget (`widget_id`). If `analyze` is set (a chart), send it to
    `POST /api/analyze`, wait for the job and set `widget.insight_id`. Send
    `widget` to `POST /api/dashboards/{dashboard_id}/widgets`: it holds the
    section of the old widget and no position, so it goes to the end of
    that section."""

    dashboard_id: str
    widget_id: str
    widget_label: str
    dataset_name: str
    old_start_date: Optional[str] = None
    old_end_date: Optional[str] = None
    analyze: Optional[ZapAnalyzeBody] = None
    widget: ZapPlacedWidgetBody


class ZapStep(BaseModel):
    """One step of the plan. The frontend runs the steps in order.

    Map page:

    - `dataset`: `args` is the `dataset` object that pick_dataset streams.
    - `area`: `args` is a `ZapArea`.
    - `analysis`: `args` is a `ZapAnalysis`; the frontend runs it through
      POST /api/analyze.

    Dashboard page:

    - `add_chart`: `args` is a `ZapAddChartArgs`.
    - `add_map`: `args` is a `ZapAddMapArgs`.
    - `add_template`: `args` is a `ZapAddTemplateArgs`.
    - `add_imagery`: `args` is a `ZapAddImageryArgs`.
    - `add_section`: `args` is a `ZapAddSectionArgs`.
    - `move`: `args` is a `ZapMoveArgs`.
    - `resize`: `args` is a `ZapResizeArgs`.
    - `rename`: `args` is a `ZapRenameArgs`.
    - `change_period`: `args` is a `ZapChangePeriodArgs`.
    """

    kind: Literal[
        "dataset",
        "area",
        "analysis",
        "add_chart",
        "add_map",
        "add_template",
        "add_imagery",
        "add_section",
        "move",
        "resize",
        "rename",
        "change_period",
    ]
    title: str
    detail: str = ""
    args: dict[str, Any]


class ZapPlan(BaseModel):
    """The steps for the frontend to run at once, in order, and what the
    decider answered. The planner does not ask for a confirmation: zap only
    adds and changes the layout, and the frontend can undo each step."""

    steps: list[ZapStep]
    decisions: list[ZapDecision]
    notes: list[str] = Field(default_factory=list)
