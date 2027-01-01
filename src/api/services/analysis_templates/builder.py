"""Run an analysis template against a dashboard.

``apply_template`` is the one builder for every template. The API endpoint
and the agent tool both call it.

1. Take the first AOI of the dashboard.
2. Resolve "today" one time for the request, and the day the period ends
   on: today, or the latest alert date for a template that counts back from
   it. Get the period from the template arguments.
3. Build every widget concurrently. Each widget builder clamps the period to
   its dataset and gets its own copy of the AOI, because the analytics
   handler changes its input in place (it strips the GADM level suffix).
   Builders that need the same data share one analytics pull.
   A builder returns data. It does not write to the database.
4. A failed required widget stops the build with nothing written. A failed
   optional widget adds a warning and is left out.
5. Write the title and the description (``text``) for the dates the data
   covers.
6. Write the section, its widgets and the new insights in one transaction.
"""

import asyncio
import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any, Awaitable, Callable, Optional, Sequence
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import pandas as pd

from src.agent.datasets.config import DATASETS
from src.agent.datasets.dates import revise_date_range
from src.agent.datasets.handlers.analytics_handler import (
    INTEGRATED_ALERTS_ID,
    NATURAL_FOREST_DEFAULT_CANOPY_COVER,
    AnalyticsHandler,
)
from src.agent.datasets.handlers.base import (
    DataPullResult,
    DataSourceHandler,
)
from src.agent.datasets.tiles import get_tile_services_for_dataset
from src.agent.i18n import t
from src.agent.imagery import ImageryRequest, Sentinel2ImageryProvider
from src.agent.language import DEFAULT_LANGUAGE
from src.agent.subagents.analyst.charts import Insight, InsightChart
from src.api.data_models import DashboardOrm
from src.api.repositories import dashboard_writer
from src.api.repositories.dashboard_writer import SectionWidget
from src.api.repositories.statistics_writer import PulledStatistics
from src.api.services.alerts_list import (
    AlertsList,
    AlertsListService,
    InvalidWindowError,
    LatestAlertDateSource,
    UnsupportedAreaError,
)
from src.api.services.analysis_inputs import pulled_statistics
from src.api.services.analysis_templates.models import (
    AlertsWidgetSpec,
    AnalysisTemplate,
    ChartWidgetSpec,
    FireAlertsWidgetSpec,
    ImageryWidgetSpec,
    LayerWidgetSpec,
    NaturalForestLossWidgetSpec,
    TemplateArgs,
    TextWidgetSpec,
)
from src.api.services.analysis_templates.text import generate_section_text
from src.api.services.analyze import AnalyzeService
from src.api.services.charts import column_to_rows
from src.api.services.charts.curated import build_curated_charts
from src.api.services.charts.facts import (
    chart_facts,
    hectares,
    percent,
)
from src.api.services.charts.tcl_natural_forest import (
    TCLNaturalForestChartGenerator,
    natural_forest_totals,
    split_by_year,
)
from src.api.services.dashboard_alerts import (
    AlertsUnavailableError,
    AnalyticsAlertsSource,
)
from src.api.services.dashboard_aoi import dashboard_aoi
from src.api.services.fire_alerts_list import (
    AnalyticsFireAlertsLatestDate,
    FireAlertsList,
    FireAlertsListService,
)
from src.api.services.widget_configs import (
    dataset_config,
    imagery_config,
    widget_config,
)
from src.shared.geocoding_helpers import fetch_aoi_bbox_or_none
from src.shared.logging_config import get_logger

logger = get_logger(__name__)


class TemplateError(Exception):
    """The build cannot finish. Nothing was written."""


class NoAreaError(TemplateError):
    """The dashboard has no AOI to build the section for."""


class WidgetFailedError(TemplateError):
    """A required widget failed, for example the analytics pull."""


class UnusableAreaError(WidgetFailedError):
    """A required widget failed because of the area (for example it is too
    small to hold a pixel), so retrying with the same area cannot work."""


class PeriodUnavailableError(TemplateError):
    """The day the template's period ends on could not be read."""


class DashboardGoneError(TemplateError):
    """The dashboard was deleted during the build."""


@dataclass
class TemplateResult:
    section_id: str
    widget_ids: list[str]
    title: str
    description: str
    warnings: list[str] = field(default_factory=list)


class _SharedPulls(DataSourceHandler):
    """The analytics handler of one template build: one pull per payload.

    The builders run concurrently, and two of them can need the same data,
    such as the integrated alerts chart and the alerts list. The analytics
    API runs both of two identical requests that arrive together, so here
    the second caller awaits the first caller's pull instead. Callers get
    the same result object and must not change it.
    """

    def __init__(self, handler: DataSourceHandler):
        self._handler = handler
        self._pulls: dict[str, asyncio.Future[DataPullResult]] = {}

    def can_handle(self, dataset: Any) -> bool:
        return self._handler.can_handle(dataset)

    async def pull_data(
        self,
        query: str,
        dataset: dict,
        start_date: str,
        end_date: str,
        change_over_time_query: bool,
        aois: list[dict],
    ) -> DataPullResult:
        key = json.dumps(
            [
                query,
                dataset,
                start_date,
                end_date,
                change_over_time_query,
                [
                    [aoi.get("source"), aoi.get("src_id"), aoi.get("subtype")]
                    for aoi in aois
                ],
            ],
            sort_keys=True,
            default=str,
        )
        if key not in self._pulls:
            # Copies, because the handler changes its input in place.
            self._pulls[key] = asyncio.ensure_future(
                self._handler.pull_data(
                    query=query,
                    dataset=dict(dataset),
                    start_date=start_date,
                    end_date=end_date,
                    change_over_time_query=change_over_time_query,
                    aois=[dict(aoi) for aoi in aois],
                )
            )
        return await self._pulls[key]


@dataclass(frozen=True)
class BuildContext:
    """What every widget builder reads. ``aoi`` is the dashboard's first
    AOI as a reference dict; a builder must copy it before use. ``handler``
    is the build's analytics handler, shared by all its builders;
    ``latest_alerts`` and ``latest_fire_alerts`` read the newest date of
    the integrated and the fire alerts data."""

    aoi: dict
    start: date
    end: date
    language: str
    handler: DataSourceHandler
    latest_alerts: LatestAlertDateSource
    latest_fire_alerts: LatestAlertDateSource


@dataclass
class BuiltWidget:
    """A widget ready to write, and the facts the text model reads."""

    widget: SectionWidget
    # One line for the text prompt, e.g. "chart: Integrated alerts".
    summary: str
    charts: list[InsightChart] = field(default_factory=list)
    # Sentences computed in code that the description must give, in the
    # user's language, e.g. a share the model must not work out itself.
    facts: list[str] = field(default_factory=list)
    # The dates the widget's data covers, clamped to its dataset. None for
    # imagery, which is of one date.
    period: Optional[tuple[str, str]] = None


def _dataset_record(dataset_id: int) -> dict:
    record = next((d for d in DATASETS if d["dataset_id"] == dataset_id), None)
    if record is None:
        raise WidgetFailedError(f"Dataset {dataset_id} is not in the catalog.")
    return record


async def _period(
    dataset_id: int,
    context: BuildContext,
    context_layer: Optional[str] = None,
) -> tuple[str, str]:
    """The requested period, clamped to the range of the dataset and of its
    context layer (natural forest starts in 2021)."""
    start, end, _ = await revise_date_range(
        context.start.isoformat(),
        context.end.isoformat(),
        dataset_id,
        context_layer,
    )
    return start, end


async def _pull_rows(
    dataset_id: int,
    context: BuildContext,
    start: str,
    end: str,
    **options,
) -> tuple[list[dict], PulledStatistics]:
    """The rows of one analytics pull for the period, and the statistics
    record of the pull. A successful pull with no rows gives [], as nothing
    happened in the period; a failed pull raises. ``options`` go to
    ``AnalyzeService.analyze``."""
    record = _dataset_record(dataset_id)
    # No generators: the caller builds the charts from the rows.
    service = AnalyzeService(context.handler, ())
    result = await service.analyze(
        aois=[dict(context.aoi)],
        dataset_id=dataset_id,
        start_date=start,
        end_date=end,
        **options,
    )
    if not result.data.success:
        failed = (
            UnusableAreaError
            if result.data.permanent_failure
            else WidgetFailedError
        )
        raise failed(
            f"Could not get {record['dataset_name']} data for "
            f"'{context.aoi['name']}': {result.data.message}"
        )
    aoi = context.aoi
    statistics = pulled_statistics(
        result.data,
        dataset_id=dataset_id,
        areas=[
            {
                "name": aoi["name"],
                "source": aoi["source"],
                "src_id": aoi["src_id"],
            }
        ],
        start_date=start,
        end_date=end,
        context_layer=options.get("context_layer"),
        canopy_cover=options.get("canopy_cover"),
    )
    rows = column_to_rows(result.data.data) if result.data.data else []
    return rows, statistics


async def _curated_charts(
    dataset_id: int,
    context: BuildContext,
    start: str,
    end: str,
    titles: Optional[Sequence[str]] = None,
) -> tuple[list[InsightChart], PulledStatistics]:
    """The dataset's curated charts for the period, and the statistics
    record of the pull they are built from. ``titles`` keeps the charts
    with those title keys. With no rows the chart has no values: nothing
    happened in the period, and that is a result."""
    record = _dataset_record(dataset_id)
    rows, statistics = await _pull_rows(dataset_id, context, start, end)
    charts = await build_curated_charts(
        dataset_id,
        rows,
        context.language,
        titles=titles,
        period=(start, end),
    )
    if not charts:
        raise WidgetFailedError(
            f"No chart is available for {record['dataset_name']}."
        )
    return charts, statistics


async def _build_chart(
    spec: ChartWidgetSpec, context: BuildContext
) -> BuiltWidget:
    record = _dataset_record(spec.dataset_id)
    start, end = await _period(spec.dataset_id, context)
    charts, statistics = await _curated_charts(
        spec.dataset_id, context, start, end, titles=spec.charts
    )
    facts = await chart_facts(
        spec.facts,
        charts[0],
        aoi_name=context.aoi["name"],
        start=start,
        end=end,
        language=context.language,
    )
    return BuiltWidget(
        widget=SectionWidget(
            widget_type="insight",
            config={},
            insight=Insight(charts=charts),
            statistics=[statistics],
        ),
        summary=f"chart: {record['dataset_name']}, {start} to {end}",
        charts=charts,
        facts=facts,
        period=(start, end),
    )


def _layer_snapshot(
    dataset_id: int, context_layer: Optional[str], start: str, end: str
) -> dict:
    """The same tile layer the chat path resolves: ``pick_dataset`` passes
    its selection and the catalog row to ``get_tile_services_for_dataset``.
    Here the selection is a stub with the context layer and no parameters,
    which gives the dataset defaults (for example a canopy threshold of 30,
    or 10 with natural forest). The snapshot is what a map widget stores.
    """
    record = _dataset_record(dataset_id)
    selection = SimpleNamespace(
        dataset_id=dataset_id,
        context_layer=context_layer,
        parameters=None,
    )
    tile_url, context_layers, layers = get_tile_services_for_dataset(
        selection, pd.Series(record), start, end
    )
    snapshot = dataset_config(
        {
            "dataset": {
                "dataset_id": dataset_id,
                "dataset_name": record["dataset_name"],
                "tile_url": tile_url,
                "context_layer": context_layer,
                "selected_layer": None,
                "context_layers": [
                    layer.model_dump() for layer in context_layers
                ],
                "parameters": None,
                "layers": [layer.model_dump() for layer in layers],
                "start_date": start,
                "end_date": end,
            }
        }
    )
    if snapshot is None:
        raise WidgetFailedError(
            f"{record['dataset_name']} has no map layer to show."
        )
    return snapshot


async def _build_layer(
    spec: LayerWidgetSpec, context: BuildContext
) -> BuiltWidget:
    record = _dataset_record(spec.dataset_id)
    start, end = await _period(spec.dataset_id, context, spec.context_layer)
    snapshot = _layer_snapshot(spec.dataset_id, spec.context_layer, start, end)
    name = record["dataset_name"]
    if spec.context_layer:
        name += f" with the {spec.context_layer} context layer"
    return BuiltWidget(
        widget=SectionWidget(
            widget_type="map", config=widget_config("dataset", snapshot, None)
        ),
        summary=f"map layer: {name}, {start} to {end}",
        period=(start, end),
    )


async def _build_natural_forest_loss(
    spec: NaturalForestLossWidgetSpec, context: BuildContext
) -> BuiltWidget:
    """The natural forest split of tree cover loss, and its share as a fact.

    Two pulls at the canopy threshold of the natural forest map layer: tree
    cover loss in natural forest, and all tree cover loss. The analytics
    API takes no threshold with its own split by natural forest class, so
    other tree cover is the difference of the two.

    The share is computed here, not by the text model. With no loss the
    fact says so; there is no share to compute.
    """
    record = _dataset_record(spec.dataset_id)
    start, end = await _period(spec.dataset_id, context, "natural_forest")
    (natural_rows, natural_pull), (all_rows, all_pull) = await asyncio.gather(
        _pull_rows(
            spec.dataset_id,
            context,
            start,
            end,
            context_layer="natural_forest",
            canopy_cover=NATURAL_FOREST_DEFAULT_CANOPY_COVER,
        ),
        _pull_rows(
            spec.dataset_id,
            context,
            start,
            end,
            canopy_cover=NATURAL_FOREST_DEFAULT_CANOPY_COVER,
        ),
    )
    try:
        rows = split_by_year(natural_rows, all_rows)
    except ValueError as error:
        raise WidgetFailedError(
            f"Unexpected {record['dataset_name']} data for "
            f"'{context.aoi['name']}': {error}"
        ) from error
    natural_ha, total_ha = natural_forest_totals(rows)
    charts = await build_curated_charts(
        spec.dataset_id,
        rows,
        context.language,
        [TCLNaturalForestChartGenerator(int(start[:4]), int(end[:4]))],
    )

    values = {
        "aoi_name": context.aoi["name"],
        "start_year": start[:4],
        "end_year": end[:4],
    }
    if total_ha > 0:
        fact = await t(
            "analysis_template.natural_forest_loss.share",
            context.language,
            share=percent(natural_ha, total_ha),
            natural_ha=hectares(natural_ha),
            total_ha=hectares(total_ha),
            **values,
        )
    else:
        fact = await t(
            "analysis_template.natural_forest_loss.no_loss",
            context.language,
            **values,
        )
    return BuiltWidget(
        widget=SectionWidget(
            widget_type="insight",
            config={},
            insight=Insight(charts=charts),
            # The chart is the split of the two pulls above.
            statistics=[natural_pull, all_pull],
        ),
        summary=(
            f"chart: {record['dataset_name']} per year, natural forest "
            "(SBTN Natural Lands Map 2020) and other tree cover, "
            f"{NATURAL_FOREST_DEFAULT_CANOPY_COVER}% canopy density "
            f"threshold, {start} to {end}"
        ),
        charts=charts,
        facts=[fact],
        period=(start, end),
    )


# The SBTN Natural Lands Map classes that are natural forest: natural
# forests, mangroves, wetland natural forests and peat natural forests. The
# analytics API's natural_forests land filter keeps the same classes.
NATURAL_FOREST_CLASSES = (2, 5, 8, 9)
# The land overlays the alerts widget carries for its map, one per land
# filter of the alerts list and named after it, so the frontend overlays the
# one the list is filtered to. Both draw the integrated alerts natural_lands
# context layer (the SBTN Natural Lands Map); each keeps the classes given,
# or every class the catalog layer shows for None.
ALERTS_LAND_OVERLAYS: dict[str, Optional[tuple[int, ...]]] = {
    "natural_lands": None,
    "natural_forests": NATURAL_FOREST_CLASSES,
}


def _only_classes(tile_url: str, classes: tuple[int, ...]) -> str:
    """The Natural Lands Map tile URL drawing only ``classes``: the colormap
    keeps their entries (the catalog's colours), and the expression sets
    every other class to 0, which the colormap leaves transparent. Built
    from the catalog URL, so a colormap change there flows through."""
    url = urlsplit(tile_url)
    query = dict(parse_qsl(url.query, keep_blank_values=True))
    colormap = json.loads(query["colormap"])
    query["colormap"] = json.dumps({str(c): colormap[str(c)] for c in classes})
    query["expression"] = "+".join(f"asset*(asset=={c})" for c in classes)
    return urlunsplit(url._replace(query=urlencode(query, quote_via=quote)))


def _land_overlays(start: str, end: str) -> list[dict]:
    """The alerts widget's land overlays as snapshot context layers."""
    layers = _layer_snapshot(
        INTEGRATED_ALERTS_ID, "natural_lands", start, end
    )["context_layers"]
    (natural_lands,) = [
        entry for entry in layers if entry["name"] == "natural_lands"
    ]
    return [
        {
            "name": name,
            "tile_url": natural_lands["tile_url"]
            if classes is None
            else _only_classes(natural_lands["tile_url"], classes),
        }
        for name, classes in ALERTS_LAND_OVERLAYS.items()
    ]


async def _alerts_fact(
    alerts: AlertsList, context: BuildContext
) -> Optional[str]:
    """The alerts of the list's new week (the 7 days to the latest alert
    date), over the part of it that the period covers. None when the
    period and the week do not meet."""
    week = alerts.new_week
    start = max(week.start_date, alerts.start_date)
    end = min(week.end_date, alerts.end_date)
    if start > end:
        return None
    values = {
        "aoi_name": context.aoi["name"],
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
    }
    new_days = [row for row in alerts.rows if row.new]
    if not new_days:
        return await t(
            "analysis_template.alerts.no_alerts", context.language, **values
        )
    return await t(
        "analysis_template.alerts.week",
        context.language,
        days=len(new_days),
        area_ha=hectares(math.fsum(row.total_ha for row in new_days)),
        **values,
    )


def _alerts_widget_config(context: BuildContext, snapshot: dict) -> dict:
    """Build the config of a live alerts list widget, the shape the
    frontend reads for both alert lists: the area, the period length and
    the map layer."""
    return {
        "alerts": {
            "aoi": {
                key: context.aoi[key]
                for key in ("source", "src_id", "subtype", "name")
            },
            # The length of the template's period, which the chart shares,
            # both ends counted.
            "days": (context.end - context.start).days + 1,
        },
        "dataset": snapshot,
    }


async def _build_alerts(
    spec: AlertsWidgetSpec, context: BuildContext
) -> BuiltWidget:
    """The live alerts list and its map: the area, the period length and
    the alerts layer. The frontend fetches the rows, so none are stored.

    The one pull here, shared with an alerts chart in the same build, gives
    the new week as a fact for the description, so the text and the list's
    NEW rows name the same days.
    """
    record = _dataset_record(spec.dataset_id)
    try:
        # The service clamps the period to the data as _period does for the
        # chart, so the two pull the same dates. It copies the area.
        alerts = await AlertsListService(
            context.handler, context.latest_alerts
        ).list(context.aoi, context.start, context.end, today=context.end)
    except (UnsupportedAreaError, InvalidWindowError) as error:
        raise WidgetFailedError(str(error)) from error
    except AlertsUnavailableError as error:
        raise WidgetFailedError(
            f"Could not get {record['dataset_name']} data for "
            f"'{context.aoi['name']}': {error}"
        ) from error
    start, end = alerts.start_date.isoformat(), alerts.end_date.isoformat()
    fact = await _alerts_fact(alerts, context)
    snapshot = _layer_snapshot(spec.dataset_id, None, start, end)
    # The snapshot's own context_layer stays None, so the map shows alerts
    # on all land until the list is filtered.
    snapshot["context_layers"] = _land_overlays(start, end)
    return BuiltWidget(
        widget=SectionWidget(
            widget_type="alerts",
            config=_alerts_widget_config(context, snapshot),
        ),
        summary=(
            f"alerts list and map: {record['dataset_name']}, high and "
            f"highest confidence, {start} to {end}"
        ),
        facts=[fact] if fact else [],
        period=(start, end),
    )


async def _fire_alerts_fact(
    fires: FireAlertsList, context: BuildContext
) -> str:
    """The fire alert detections of the period, without the area's name:
    the section's description does not name it."""
    values = {
        "start_date": fires.start_date.isoformat(),
        "end_date": fires.end_date.isoformat(),
    }
    days_with_fires = [row for row in fires.rows if row.total]
    if not days_with_fires:
        return await t(
            "analysis_template.fire_alerts.none", context.language, **values
        )
    return await t(
        "analysis_template.fire_alerts.period",
        context.language,
        count=fires.total_alert_count,
        days=len(days_with_fires),
        **values,
    )


async def _build_fire_alerts(
    spec: FireAlertsWidgetSpec, context: BuildContext
) -> BuiltWidget:
    """The live fire alerts list and its map: the area, the period length
    and the fire alerts layer. The frontend fetches the rows, so none are
    stored; the one pull here gives the period's detections as a fact."""
    record = _dataset_record(spec.dataset_id)
    try:
        fires = await FireAlertsListService(
            context.handler, context.latest_fire_alerts
        ).list(context.aoi, context.start, context.end)
    except (UnsupportedAreaError, InvalidWindowError) as error:
        raise WidgetFailedError(str(error)) from error
    except AlertsUnavailableError as error:
        raise WidgetFailedError(
            f"Could not get {record['dataset_name']} data for "
            f"'{context.aoi['name']}': {error}"
        ) from error
    start, end = fires.start_date.isoformat(), fires.end_date.isoformat()
    return BuiltWidget(
        widget=SectionWidget(
            widget_type="fire_alerts",
            config=_alerts_widget_config(
                context, _layer_snapshot(spec.dataset_id, None, start, end)
            ),
        ),
        summary=(
            f"fire alerts list and map: {record['dataset_name']}, low, "
            f"nominal and high confidence, {start} to {end}"
        ),
        facts=[await _fire_alerts_fact(fires, context)],
        period=(start, end),
    )


_IMAGERY_PROVIDER = Sentinel2ImageryProvider()


async def _build_imagery(
    spec: ImageryWidgetSpec, context: BuildContext
) -> BuiltWidget:
    # The dashboard AOI has no bbox, and the provider needs one to refuse an
    # area that is too large. Without a bbox the provider skips that check,
    # so a missing bbox does not refuse a small area with a wrong number.
    aoi = dict(context.aoi)
    aoi["bbox"] = await fetch_aoi_bbox_or_none(aoi["source"], aoi["src_id"])
    result = await _IMAGERY_PROVIDER.get_imagery(
        ImageryRequest(
            aois=[aoi],
            target_date=context.end,
            language=context.language,
            window_days=spec.window_days,
            max_cloud_cover=spec.max_cloud_cover,
        )
    )
    snapshot = (
        imagery_config({"imagery": result.imagery.model_dump()})
        if result.imagery is not None
        else None
    )
    if snapshot is None:
        raise WidgetFailedError(result.message)
    return BuiltWidget(
        widget=SectionWidget(
            widget_type="map", config=widget_config("imagery", snapshot, None)
        ),
        summary=(
            "map: Sentinel-2 satellite imagery around "
            f"{snapshot['target_date']}"
        ),
    )


async def _build_text(
    spec: TextWidgetSpec, context: BuildContext
) -> BuiltWidget:
    text = await t(spec.text_key, context.language)
    # t() gives "" for an unknown key, which would write an empty card.
    if not text.strip():
        raise WidgetFailedError(f"The text '{spec.text_key}' is missing.")
    return BuiltWidget(
        widget=SectionWidget(
            widget_type="text",
            # Fixed copy, not AI output: the frontend captions it as curated.
            config={"text": text, "source": "template"},
        ),
        # On one line, so the note stays one item of the prompt's list.
        summary=f"fixed text: {' '.join(text.split())}",
    )


_BUILDERS: dict[str, Callable[..., Awaitable[BuiltWidget]]] = {
    "chart": _build_chart,
    "layer": _build_layer,
    "imagery": _build_imagery,
    "natural_forest_loss": _build_natural_forest_loss,
    "alerts": _build_alerts,
    "fire_alerts": _build_fire_alerts,
    "text": _build_text,
}


def _error_text(error: BaseException) -> str:
    """The error's message, or its repr when the message is empty, as for
    ``httpx.ReadTimeout()``, so a log line always names the cause."""
    return str(error) or repr(error)


async def _run_builder(spec, context: BuildContext):
    """A built widget with the spec's size, or the exception that stopped
    it."""
    try:
        built = await _BUILDERS[spec.kind](spec, context)
    except Exception as error:
        logger.warning(
            "analysis_template_widget_failed",
            kind=spec.kind,
            required=spec.required,
            error=_error_text(error),
            # A TemplateError is an expected failure with its own message;
            # anything else is a bug, and its traceback is the cause.
            exc_info=None if isinstance(error, TemplateError) else error,
        )
        return error
    if spec.size is not None:
        built.widget.config["size"] = spec.size
    return built


async def read_period_end(
    period_end: str,
    today: date,
    handler: DataSourceHandler,
    latest_alerts: LatestAlertDateSource,
    latest_fire_alerts: LatestAlertDateSource,
) -> date:
    """Read the day a template's period ends on. When the integrated alerts
    date cannot be read, the build goes on with today. A fire alerts
    template raises ``PeriodUnavailableError`` instead: a guessed end would
    show zeros for days the data may not reach."""
    if period_end == "latest_alert":
        return (
            await AlertsListService(
                handler, latest_alerts
            ).resolve_latest_alert_date(today)
            or today
        )
    if period_end == "latest_fire_alert":
        try:
            return await latest_fire_alerts.latest_alert_date()
        except AlertsUnavailableError as error:
            raise PeriodUnavailableError(
                f"Could not read the latest fire alerts date: {error}"
            ) from error
    return today


async def apply_template(
    dashboard: DashboardOrm,
    template: AnalysisTemplate,
    args: TemplateArgs,
    user_id: str,
    language: Optional[str] = None,
    thread_id: Optional[str] = None,
) -> TemplateResult:
    """Build ``template`` on ``dashboard`` as one new section.

    The caller checks that ``user_id`` owns the dashboard and validates
    ``args`` with ``template.parse_args``. Raises a ``TemplateError`` subclass when
    the build cannot finish; nothing is written then.
    """
    aoi = dashboard_aoi(dashboard)
    if aoi is None:
        raise NoAreaError(
            f"Dashboard '{dashboard.name}' has no area. Add an area first."
        )
    today = date.today()
    analytics = AnalyticsHandler()
    handler = _SharedPulls(analytics)
    latest_alerts = AnalyticsAlertsSource(analytics, analytics.BASE_URL)
    latest_fire_alerts = AnalyticsFireAlertsLatestDate(analytics.BASE_URL)
    period_end = await read_period_end(
        template.period_end,
        today,
        handler,
        latest_alerts,
        latest_fire_alerts,
    )
    start, end = args.period(period_end)
    context = BuildContext(
        aoi=aoi,
        start=start,
        end=end,
        language=language or DEFAULT_LANGUAGE,
        handler=handler,
        latest_alerts=latest_alerts,
        latest_fire_alerts=latest_fire_alerts,
    )
    logger.info(
        "analysis_template_build_started",
        template=template.name,
        dashboard_id=str(dashboard.id),
        aoi=f"{aoi['source']}/{aoi['src_id']}",
        args=args.model_dump(mode="json"),
    )

    outcomes = await asyncio.gather(
        *(_run_builder(spec, context) for spec in template.widgets)
    )

    built: list[BuiltWidget] = []
    warnings: list[str] = []
    for spec, outcome in zip(template.widgets, outcomes):
        if isinstance(outcome, BuiltWidget):
            built.append(outcome)
            continue
        is_template_error = isinstance(outcome, TemplateError)
        message = (
            str(outcome)
            if is_template_error
            else f"The {spec.kind} widget failed."
        )
        if spec.required:
            # A required widget failed, so the section fails. Its callers
            # (the dashboard route and the chat tool) only report `message`,
            # so log the cause here. Only an exception that isn't a
            # TemplateError gets a traceback, because it implies a bug.
            # An area that can't be analysed is the user's input, not a fault.
            log = (
                logger.warning
                if isinstance(outcome, UnusableAreaError)
                else logger.error
            )
            log(
                "analysis_template_required_widget_failed",
                template=template.name,
                dashboard_id=str(dashboard.id),
                aoi=f"{aoi['source']}/{aoi['src_id']}",
                kind=spec.kind,
                error=_error_text(outcome),
                exc_info=None if is_template_error else outcome,
            )
            raise (
                UnusableAreaError
                if isinstance(outcome, UnusableAreaError)
                else WidgetFailedError
            )(message) from outcome
        warnings.append(message)

    # The section covers the dates of its data, not the requested period:
    # an annual dataset stops at its last year (tree cover loss at 2025)
    # while the imagery is of today.
    periods = [widget.period for widget in built if widget.period]
    start_date = min((s for s, _ in periods), default=start.isoformat())
    end_date = max((e for _, e in periods), default=end.isoformat())
    title, description = await generate_section_text(
        template,
        aoi_name=aoi["name"],
        start_date=start_date,
        end_date=end_date,
        widget_summaries=[widget.summary for widget in built],
        charts=[chart for widget in built for chart in widget.charts],
        language=context.language,
        facts=[fact for widget in built for fact in widget.facts],
    )

    written = await dashboard_writer.add_section_with_widgets(
        str(dashboard.id),
        title=title,
        description=description,
        widgets=[widget.widget for widget in built],
        user_id=user_id,
        thread_id=thread_id,
        template={
            "name": template.name,
            "args": args.model_dump(mode="json"),
            "start_date": start_date,
            "end_date": end_date,
            "built_at": datetime.now().isoformat(),
        },
    )
    if written is None:
        raise DashboardGoneError(
            f"Dashboard {dashboard.id} was deleted during the build."
        )
    section_id, widget_ids = written
    logger.info(
        "analysis_template_build_finished",
        template=template.name,
        dashboard_id=str(dashboard.id),
        section_id=section_id,
        widgets=len(widget_ids),
        warnings=len(warnings),
    )
    return TemplateResult(
        section_id=section_id,
        widget_ids=widget_ids,
        title=title,
        description=description,
        warnings=warnings,
    )
