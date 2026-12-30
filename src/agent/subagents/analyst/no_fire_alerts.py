"""Answer from fire alerts pulls that have no alerts, without a chart."""

from typing import Optional, Sequence

from src.agent.datasets.handlers.analytics_handler import VIIRS_FIRE_ALERTS_ID
from src.agent.i18n import t

# Model-facing, so English like the other tool instructions.
NO_CHART_INSTRUCTION = (
    "No chart was made, because there is nothing to draw. Tell the user that "
    "there were no fire alerts, with the period. Do not describe a chart, and "
    "do not call generate_insights again for this question."
)


def is_fire_alerts_pull(statistics: dict) -> bool:
    """Tell whether a pull is of VIIRS fire alerts."""
    return statistics.get("dataset_id") == VIIRS_FIRE_ALERTS_ID


def has_no_fire_alerts(result: Optional[dict]) -> bool:
    """Tell whether a pulled result counts no alerts. False for a result that
    did not load or has no counts: that is missing data, not a count of 0."""
    if not result or "alert_count" not in result:
        return False
    return all(count == 0 for count in result["alert_count"])


async def describe_no_fire_alerts(pulls: Sequence[dict], language: str) -> str:
    """Write the tool message for pulls without alerts: the areas and the
    period of each, then how to answer."""
    lines = []
    for pull in pulls:
        sentence = await t(
            "analysis_template.fire_alerts.none",
            language,
            start_date=pull["start_date"],
            end_date=pull["end_date"],
        )
        lines.append(f"{', '.join(pull['aoi_names'])}: {sentence}")
    return "\n".join([*lines, "", NO_CHART_INSTRUCTION])
