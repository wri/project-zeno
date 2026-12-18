"""Base classes and types for code executors."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Literal, Optional, Protocol, Union, get_args

import pandas as pd
from pydantic import BaseModel, Field, model_validator

# The chart types the frontend can render. `ChartType` is the validating
# annotation; `CHART_TYPES` the same names as plain strings for prompts.
ChartType = Literal[
    "line",
    "bar",
    "stacked-bar",
    "grouped-bar",
    "pie",
    "area",
    "scatter",
    "table",
]
CHART_TYPES: tuple[str, ...] = get_args(ChartType)
CHART_TYPES_WITHOUT_AXIS = {"pie", "table", "hierarchical-bar"}


class ChartInsight(BaseModel):
    """
    Represents a chart-based insight with Recharts-compatible data.
    """

    title: str = Field(description="Clear, descriptive title for the chart")
    chart_type: str = Field(
        description="Chart type: " + ", ".join(f"'{t}'" for t in CHART_TYPES)
    )
    x_axis: str = Field(
        description="Name of the field to use for X-axis (for applicable chart types)"
    )
    y_axis: str = Field(
        default="",
        description="Name of the field to use for Y-axis. Required for single-series charts. Leave empty for multi-series charts and populate series_fields instead.",
    )
    color_field: str = Field(
        default="",
        description="Optional field name for color grouping/categorization",
    )
    stack_field: str = Field(
        default="",
        description="Field name for stacking data (for stacked-bar charts)",
    )
    group_field: str = Field(
        default="",
        description="Field name for grouping bars (for grouped-bar charts)",
    )
    series_fields: List[str] = Field(
        default=[],
        description="List of field names for multiple data series (for multi-series charts). Required when y_axis is empty.",
    )

    @model_validator(mode="after")
    def validate_axis_config(self) -> "ChartInsight":
        if self.chart_type not in CHART_TYPES_WITHOUT_AXIS:
            if not self.y_axis and not self.series_fields:
                raise ValueError(
                    f"Chart '{self.title}' (type '{self.chart_type}') is missing axis "
                    "configuration: set 'y_axis' for single-series charts or "
                    "'series_fields' for multi-series charts"
                )
        return self


class MultiChartInsight(BaseModel):
    """
    The chart spec(s) the code executor produces from a single analysis. Used
    when the data supports multiple visualizations (e.g., tree cover loss AND
    emissions).

    Charts only — the narrative (insight text + follow-ups) is produced by a
    separate text stage (`InsightTextGenerator`), not the executor.
    """

    charts: List[ChartInsight] = Field(
        min_length=1,
        max_length=2,
        description="List of 1-2 charts to display, each with title, type, and field mappings",
    )


class PartType(Enum):
    TEXT_OUTPUT = "text_output"
    CODE_BLOCK = "code_block"
    EXECUTION_OUTPUT = "execution_output"


class CodeActPart(BaseModel):
    type: PartType
    content: str


@dataclass
class ExecutionResult:
    """Result from code execution."""

    parts: List[CodeActPart]
    chart_data: Optional[List[Dict]]
    insight: Optional[MultiChartInsight]

    error: Optional[str] = None


@dataclass(frozen=True)
class PullRef:
    """A pull that the executor loads itself from the analytics API."""

    pull_id: str
    url: str  # https URL of the pull result
    names: dict = field(default_factory=dict)  # aoi_id -> area name
    lgms: bool = False


# One input of the analysis and its display name: a DataFrame, or a reference
# to a pull for an executor that loads the pulls itself.
AnalysisInput = tuple[Union[PullRef, pd.DataFrame], str]


class CodeExecutor(Protocol):
    """Runs the analysis code for ``generate_insights``.

    An executor gets the prompt and the inputs, lets a model write and run
    Python on the data, and returns what the code saved (``chart_data.csv``
    and ``insight.json``) as an ``ExecutionResult``.

    ``loads_pulls`` tells the caller what inputs to give. False: a
    DataFrame for each pull (the Gemini executor sends each one as CSV
    inline data). True: a ``PullRef`` for each pull with a source URL, and a
    DataFrame only for a pull with inline data (old threads).

    ``load_rule`` is the line of the executor workflow that tells the model
    how to load the inputs.
    """

    loads_pulls: bool
    load_rule: str

    def build_file_references(self, inputs: List[AnalysisInput]) -> str:
        """The prompt section that tells the model where each input is."""
        ...

    async def execute(
        self, prompt: str, inputs: List[AnalysisInput]
    ) -> ExecutionResult:
        """Run the analysis. Errors are returned in ``error``, not raised."""
        ...
