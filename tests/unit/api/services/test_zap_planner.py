"""Tests for the zap planner: decider answers to plan steps."""

from datetime import date

import pandas as pd
import pytest

from src.api.services.zap import options as o
from src.api.services.zap import planner
from src.api.services.zap.decider import Answer
from src.api.services.zap.models import ZapArea, ZapCurrent
from src.api.services.zap.words import time_options

TODAY = date(2026, 10, 1)
HUELVA = {
    "src_id": "ESP.1.5_1",
    "name": "Huelva, Andalucía, Spain",
    "subtype": "state-province",
    "source": "gadm",
    "bbox": [-7.5, 37.0, -6.0, 38.2],
}


def _answers(**choices):
    return {k: Answer(choice=v, probability=0.9) for k, v in choices.items()}


@pytest.fixture
def decider(monkeypatch):
    """Answer each call with the next dict of choices; record the questions."""
    calls = []

    def install(*rounds):
        queue = list(rounds)

        async def fake_decide(state, questions):
            calls.append(questions)
            return _answers(**queue.pop(0))

        monkeypatch.setattr(planner, "decide", fake_decide)
        return calls

    async def fake_search(name, sources, user_id, limit):
        return pd.DataFrame([HUELVA])

    monkeypatch.setattr(planner, "search_aois", fake_search)
    return install


async def test_new_dataset_and_area_plan_three_steps(decider):
    calls = decider(
        dict(
            dataset="4",
            place="Huelva Spain",
            scope="single",
            analysis="yes",
            period="since-2015",
        ),
        dict(area="gadm:ESP.1.5_1", context="primary_forest", canopy=o.NONE),
    )

    plan = await planner.plan_zap(
        "Chart deforestation in Huelva since 2015", ZapCurrent(), "u", TODAY
    )

    assert [s.kind for s in plan.steps] == ["dataset", "area", "analysis"]
    dataset = plan.steps[0].args
    assert dataset["dataset_id"] == 4
    assert dataset["context_layer"] == "primary_forest"
    assert dataset["start_date"] == "2015-01-01"
    assert plan.steps[1].args["src_id"] == "ESP.1.5_1"
    analysis = plan.steps[2].args
    assert analysis["area"]["name"] == "Huelva, Andalucía, Spain"
    assert analysis["context_layer"] == "primary_forest"
    assert analysis["canopy_cover"] is None
    # The second call offers only the options of the chosen dataset.
    assert set(calls[1]) == {"area", "context", "canopy"}


async def test_keep_everything_plans_nothing(decider):
    decider(dict(dataset=o.KEEP, place=o.KEEP, scope="single", period=o.KEEP))

    plan = await planner.plan_zap("hello", ZapCurrent(), "u", TODAY)

    assert plan.steps == []


async def test_new_area_keeps_dataset_and_reruns_charts(decider):
    decider(
        dict(
            dataset=o.KEEP,
            place="Huelva",
            scope="single",
            analysis="yes",
            period=o.KEEP,
        ),
        dict(area="gadm:ESP.1.5_1", context=o.NONE, canopy=o.NONE),
    )
    current = ZapCurrent(dataset_id=4)

    plan = await planner.plan_zap(
        "how much was lost in Huelva?", current, "u", TODAY
    )

    assert [s.kind for s in plan.steps] == ["area", "analysis"]
    assert plan.steps[1].args["dataset_id"] == 4


async def test_several_areas_go_to_the_assistant(decider):
    calls = decider(
        dict(dataset="4", place="countries", scope="global", period=o.KEEP),
        dict(context=o.NONE, canopy=o.NONE),
    )

    plan = await planner.plan_zap(
        "which countries lost most forest", ZapCurrent(), "u", TODAY
    )

    assert [s.kind for s in plan.steps] == ["dataset"]
    assert plan.notes
    assert "area" not in calls[1]


async def test_new_context_on_current_area_charts_again(decider):
    decider(
        dict(
            dataset=o.KEEP,
            place=o.KEEP,
            scope="single",
            analysis="yes",
            period=o.KEEP,
        ),
        dict(context="primary_forest", canopy=o.NONE),
    )
    current = ZapCurrent(
        dataset_id=4,
        area=ZapArea(name="Pará", source="gadm", src_id="BRA.14_1"),
    )

    plan = await planner.plan_zap(
        "chart only primary forest", current, "u", TODAY
    )

    assert [s.kind for s in plan.steps] == ["dataset", "analysis"]
    assert plan.steps[1].args["area"]["src_id"] == "BRA.14_1"


async def test_no_chart_unless_asked(decider):
    decider(
        dict(
            dataset="4",
            place="Huelva",
            scope="single",
            analysis="no",
            period=o.KEEP,
        ),
        dict(area="gadm:ESP.1.5_1", context=o.NONE, canopy=o.NONE),
    )

    plan = await planner.plan_zap(
        "show tree cover loss in Huelva", ZapCurrent(), "u", TODAY
    )

    assert [s.kind for s in plan.steps] == ["dataset", "area"]
    assert "Chart" in [d.question for d in plan.decisions]


async def test_chart_of_the_current_view(decider):
    decider(
        dict(
            dataset=o.KEEP,
            place=o.KEEP,
            scope="single",
            analysis="yes",
            period=o.KEEP,
        ),
        dict(context=o.NONE, canopy=o.NONE),
    )

    plan = await planner.plan_zap(
        "chart this", ZapCurrent(dataset_id=4, area=PARA), "u", TODAY
    )

    assert [s.kind for s in plan.steps] == ["analysis"]
    assert plan.steps[0].args["area"]["src_id"] == PARA.src_id


@pytest.mark.parametrize(
    ("period", "expected"),
    [
        ("2020", ("2020-01-01", "2020-12-31")),
        ("since-2015", ("2015-01-01", "2026-10-01")),
        ("last-5-years", ("2021-01-01", "2026-10-01")),
        ("all", (None, None)),
    ],
)
def test_period_range(period, expected):
    assert o.period_range(period, TODAY) == expected


def _after(plan, current):
    """The state that the frontend keeps after it runs the steps: a
    dataset step sets the dataset fields, an area step sets the area."""
    update = {}
    for step in plan.steps:
        if step.kind == "dataset":
            params = step.args.get("parameters") or []
            canopy = next(
                (
                    int(p["values"][0])
                    for p in params
                    if p.get("name") == "canopy_cover" and p.get("values")
                ),
                None,
            )
            update.update(
                dataset_id=step.args["dataset_id"],
                start_date=str(step.args["start_date"]),
                end_date=str(step.args["end_date"]),
                context_layer=step.args.get("context_layer"),
                canopy_cover=canopy,
            )
        elif step.kind == "area":
            update["area"] = ZapArea(**step.args)
    return current.model_copy(update=update)


def _sources(plan):
    return {d.question: d.source for d in plan.decisions}


PARA = ZapArea(name="Pará", source="gadm", src_id="BRA.14_1")


def _time_key(prompt, rng):
    """The key of the time option of `prompt` with the range `rng`."""
    return next(
        key
        for key, (_, found) in time_options(prompt, TODAY).items()
        if found == rng
    )


async def test_time_words_give_the_range(decider):
    prompt = "Loss in Huelva from 2015 to 2020 at 50% canopy"
    key = _time_key(prompt, ("2015-01-01", "2020-12-31"))
    calls = decider(
        # The decider also answers the period; the time words come first.
        dict(
            dataset="4",
            place="Huelva",
            scope="single",
            period="2020",
            time=key,
        ),
        dict(area="gadm:ESP.1.5_1", context=o.NONE, canopy="50"),
    )
    searched = []

    async def fake_search(name, sources, user_id, limit):
        searched.append(name)
        return pd.DataFrame([HUELVA])

    planner.search_aois = (
        fake_search  # restored by monkeypatch in the decider fixture
    )

    plan = await planner.plan_zap(prompt, ZapCurrent(), "u", TODAY)

    assert searched == ["Huelva"]
    labels = calls[0]["time"].options
    assert labels[key] == '2015-01-01 to 2020-12-31 ("2015 to 2020")'
    assert labels[o.KEEP] == "The request names no time"
    dataset = plan.steps[0].args
    assert (dataset["start_date"], dataset["end_date"]) == (
        "2015-01-01",
        "2020-12-31",
    )
    assert dataset["parameters"][0]["values"] == [50]
    # The request writes out the canopy cover: a code rule, no question.
    assert "canopy" not in calls[1]
    assert _sources(plan)["Canopy cover"] == "code"
    assert _sources(plan)["Time"] == "decider"
    time = next(d for d in plan.decisions if d.question == "Time")
    assert time.label.startswith("2015-01-01 to 2020-12-31")
    state = _after(plan, ZapCurrent())
    assert state.area.src_id == "ESP.1.5_1"
    assert state.canopy_cover == 50


async def test_a_month_gets_its_calendar_dates(decider):
    prompt = "alerts in March 2026"
    decider(
        dict(
            dataset="11",
            place=o.KEEP,
            scope="single",
            period=o.KEEP,
            time=_time_key(prompt, ("2026-03-01", "2026-03-31")),
        ),
        dict(context=o.NONE),
    )

    plan = await planner.plan_zap(prompt, ZapCurrent(), "u", TODAY)

    assert plan.steps[0].args["start_date"] == "2026-03-01"
    assert plan.steps[0].args["end_date"] == "2026-03-31"


async def test_no_time_words_use_the_period(decider):
    calls = decider(
        dict(
            dataset="4", place=o.KEEP, scope="single", period="last-10-years"
        ),
        dict(context=o.NONE, canopy=o.NONE),
    )

    plan = await planner.plan_zap(
        "loss over the decade", ZapCurrent(), "u", TODAY
    )

    assert "time" not in calls[0]
    assert plan.steps[0].args["start_date"] == "2016-01-01"


async def test_keep_on_the_time_words_falls_back_to_the_period(decider):
    decider(
        dict(
            dataset="4",
            place=o.KEEP,
            scope="single",
            period="since-2015",
            time=o.KEEP,
        ),
        dict(context=o.NONE, canopy=o.NONE),
    )

    plan = await planner.plan_zap("loss since 2015", ZapCurrent(), "u", TODAY)

    assert plan.steps[0].args["start_date"] == "2015-01-01"


async def test_the_decider_gives_the_canopy(decider):
    calls = decider(
        dict(dataset="4", place="Huelva", scope="single", period=o.KEEP),
        dict(area="gadm:ESP.1.5_1", context=o.NONE, canopy="75"),
    )

    plan = await planner.plan_zap("Huelva 75%", ZapCurrent(), "u", TODAY)

    assert "canopy" in calls[1]
    assert _after(plan, ZapCurrent()).canopy_cover == 75


async def test_map_view_words_keep_the_area(decider):
    calls = decider(
        dict(
            dataset="10",
            place="this area",
            scope="single",
            analysis="yes",
            period=o.KEEP,
        ),
        dict(context=o.NONE),
    )

    plan = await planner.plan_zap(
        "analyze fires in this area",
        ZapCurrent(dataset_id=4, area=PARA),
        "u",
        TODAY,
    )

    assert "area" not in calls[1]
    assert [s.kind for s in plan.steps] == ["dataset", "analysis"]
    state = _after(plan, ZapCurrent(dataset_id=4, area=PARA))
    assert state.area == PARA


# --- The full current state -------------------------------------------------


FULL = ZapCurrent(
    dataset_id=4,
    area=PARA,
    start_date="2010-01-01",
    end_date="2020-12-31",
    context_layer="primary_forest",
    canopy_cover=50,
)


async def test_follow_up_keeps_forest_type_canopy_and_dates(decider):
    calls = decider(
        dict(dataset="10", place=o.KEEP, scope="single", period=o.KEEP),
        dict(context=o.KEEP),
    )

    plan = await planner.plan_zap("fires instead", FULL, "u", TODAY)

    # The decider can keep the forest type of the map.
    assert o.KEEP in calls[1]["context"].options
    dataset = plan.steps[0].args
    assert dataset["dataset_id"] == 10
    assert dataset["context_layer"] == "primary_forest"
    assert dataset["parameters"][0]["values"] == [50]
    assert (dataset["start_date"], dataset["end_date"]) == (
        "2010-01-01",
        "2020-12-31",
    )
    state = _after(plan, FULL)
    assert state == FULL.model_copy(update={"dataset_id": 10})


async def test_new_time_keeps_the_rest(decider):
    decider(
        dict(
            dataset=o.KEEP,
            place=o.KEEP,
            scope="single",
            period=o.KEEP,
            time=_time_key("since 2015", ("2015-01-01", str(TODAY))),
        ),
        dict(context=o.KEEP),
    )

    plan = await planner.plan_zap("since 2015", FULL, "u", TODAY)

    state = _after(plan, FULL)
    assert state.start_date == "2015-01-01"
    assert state.end_date == "2025-12-31"  # clamped to the dataset
    assert state.context_layer == "primary_forest"
    assert state.canopy_cover == 50


async def test_nothing_named_changes_nothing(decider):
    decider(
        dict(dataset=o.KEEP, place=o.KEEP, scope="single", period=o.KEEP),
        dict(context=o.KEEP),
    )

    plan = await planner.plan_zap("thanks!", FULL, "u", TODAY)

    assert plan.steps == []
    state = _after(plan, FULL)
    assert state == FULL


async def test_all_dates_of_a_dataset_are_not_a_period(decider):
    """The full dates of the old dataset give the full dates of the new."""
    decider(
        dict(dataset="2", place=o.KEEP, scope="single", period=o.KEEP),
    )
    current = ZapCurrent(
        dataset_id=4,
        area=PARA,
        start_date="2001-01-01",
        end_date="2025-12-31",
    )

    plan = await planner.plan_zap("grassland instead", current, "u", TODAY)

    dataset = plan.steps[0].args
    assert (dataset["start_date"], dataset["end_date"]) == (
        "2000-01-01",
        "2022-12-31",
    )


async def test_none_removes_the_forest_type(decider):
    decider(
        dict(dataset=o.KEEP, place=o.KEEP, scope="single", period=o.KEEP),
        dict(context=o.NONE),
    )

    plan = await planner.plan_zap("all tree cover", FULL, "u", TODAY)

    assert plan.steps[0].args["context_layer"] is None
    state = _after(plan, FULL)
    assert state.context_layer is None
    assert state.canopy_cover == 50


async def test_state_shows_the_driver_layer(decider):
    """Tree cover loss by driver always has the "driver" layer, and a
    follow-up with that state changes nothing."""
    decider(
        dict(dataset="8", place=o.KEEP, scope="single", period=o.KEEP),
        dict(canopy=o.NONE),
    )
    plan = await planner.plan_zap("drivers", ZapCurrent(area=PARA), "u", TODAY)
    state = _after(plan, ZapCurrent(area=PARA))
    assert state.context_layer == "driver"

    decider(
        dict(dataset=o.KEEP, place=o.KEEP, scope="single", period=o.KEEP),
        dict(canopy=o.NONE),
    )
    again = await planner.plan_zap("thanks", state, "u", TODAY)
    assert again.steps == []
