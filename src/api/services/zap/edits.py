"""The edits of zap on a dashboard (phase 5 of docs/zap-mode-plan.md):
`add_section`, `move`, `resize`, `rename` and `change_period`.

Zap only adds to a dashboard and changes its layout. It never removes a
widget or a section: `change_period` adds a new widget for the new period
and keeps the old one. A request to remove something gets no steps and a
note (the `edit` action in `dashboard.py`).

The planner changes nothing on the server. Each edit is one step with
typed args for a dashboard endpoint that exists, and the frontend runs it
with no lookup. The step contract is in the plan document ("Dashboard step
contract").

decider call 1 (in `dashboard.py`) selects the action. For an edit with a
target, decider call 2 asks the `target` question: the options are the widgets
and the sections of the dashboard (and the dashboard itself for a rename),
each with a readable label, and "none of these". The items of the last edit
(`current.last_widget_ids`, `current.last_section_ids`) come first and are
marked, so that "move that" selects them. Call 2 also asks the
destination of a move and the width of a resize. The new name of `rename` and `add_section` is
the `title` field of Clairic: the words of the user. Zap writes no text.

A target that the decider does not find gives no steps and a note.
"""

from dataclasses import dataclass
from datetime import date
from typing import Awaitable, Callable, Literal, Optional

from src.api.services.widget_configs import dataset_config, widget_config
from src.api.services.zap import options as o
from src.api.services.zap.board import (
    SIZE_LABELS,
    BoardSection,
    BoardWidget,
    ZapDashboard,
    section_label,
    widget_label,
)
from src.api.services.zap.decider import Answer, Question
from src.api.services.zap.extract import NumberExtraction, Range
from src.api.services.zap.models import (
    ZapAddSectionArgs,
    ZapAnalyzeBody,
    ZapAoi,
    ZapArea,
    ZapChangePeriodArgs,
    ZapCurrent,
    ZapDecision,
    ZapMoveArgs,
    ZapPlacedWidgetBody,
    ZapPlan,
    ZapRenameArgs,
    ZapResizeArgs,
    ZapStep,
)
from src.api.services.zap.planner import (
    CATALOG,
    QUESTION_LABELS,
    _dataset_args,
    _decision,
)

LAST_EDIT = "The last edit: "

NOTE_NO_TITLE = (
    "Write the new name in the request, for example 'rename the section to "
    "Fire season'. Zap does not make up names."
)
NOTE_NO_TARGET = (
    "Zap found no widget or section on the dashboard that fits the "
    "request. Nothing changed."
)
NOTE_NO_DESTINATION = (
    "Zap found no place to move the widget to. Name a section of the "
    "dashboard, or 'the top level'."
)
NOTE_NO_PERIOD = (
    "Name the new period, for example 'since 2015' or 'March 2026'."
)
NOTE_NO_ANALYSIS = (
    "Zap can change the period of a chart or a dataset map that it can "
    "build again. Ask the assistant for this widget."
)
NOTE_NOTHING = {
    "move": "The dashboard has no widget to move.",
    "resize": "The dashboard has no widget to resize.",
    "change_period": "The dashboard has no chart or map to change.",
}
NOTE_NO_SECTIONS = (
    "The dashboard has no section to move the widget to. Add a section "
    "first, for example 'add a section called Fires'."
)

Ask = Callable[[str, dict[str, Question]], Awaitable[dict[str, Answer]]]


@dataclass
class Target:
    key: str  # the decider option key, e.g. "w1"
    label: str  # the readable label, with no last-edit mark
    widget: Optional[BoardWidget] = None
    section: Optional[BoardSection] = None
    last: bool = False

    @property
    def option(self) -> str:
        return f"{LAST_EDIT}{self.label}" if self.last else self.label


def targets(
    board: ZapDashboard, action: str, current: ZapCurrent
) -> list[Target]:
    """The targets of an action, the items of the last edit first."""
    last_widgets = set(current.last_widget_ids or [])
    last_sections = set(current.last_section_ids or [])
    found: list[Target] = []
    if action in ("move", "resize", "change_period"):
        for i, w in enumerate(board.widget_items):
            if action == "change_period" and w.analysis is None:
                continue
            found.append(
                Target(
                    key=f"w{i + 1}",
                    label=widget_label(board, w),
                    widget=w,
                    last=w.id in last_widgets,
                )
            )
    if action == "rename":
        found.append(
            Target(
                key="dashboard",
                label=f'The dashboard name "{board.name}"',
            )
        )
    if action == "rename":
        for i, s in enumerate(board.section_items):
            found.append(
                Target(
                    key=f"s{i + 1}",
                    label=section_label(board, s),
                    section=s,
                    last=s.id in last_sections,
                )
            )
    # A stable sort keeps the dashboard order in each group.
    return sorted(found, key=lambda t: not t.last)


def _no_steps(decisions: list[ZapDecision], notes: list[str]) -> ZapPlan:
    return ZapPlan(steps=[], decisions=decisions, notes=notes)


def _plan(step: ZapStep, decisions: list[ZapDecision]) -> ZapPlan:
    return ZapPlan(steps=[step], decisions=decisions)


def _title_decision(numbers: Optional[NumberExtraction]) -> ZapDecision:
    title = numbers.title if numbers else None
    probability = numbers.title_probability if numbers else 0.0
    return ZapDecision(
        question=QUESTION_LABELS["title"],
        label=f'"{title}"' if title else "No new name in the request",
        probability=round(probability if title else 1 - probability, 3),
        source="clairic",
    )


def _years(start: Optional[str], end: Optional[str]) -> str:
    if not start or not end:
        return "all years"
    if start[:4] == end[:4]:
        return start[:7] if start[5:7] == end[5:7] else start[:4]
    return f"{start[:4]}–{end[:4]}"


async def plan_edit(
    action: str,
    board: ZapDashboard,
    area: ZapArea,
    current: ZapCurrent,
    state_text: str,
    ask: Ask,
    numbers: Optional[NumberExtraction],
    requested: Optional[Range],
    decisions: list[ZapDecision],
    today: date,
) -> ZapPlan:
    """The plan of one edit. `decisions` already holds the action decision
    (and the time decision for `change_period`)."""
    if action == "add_section":
        decisions.append(_title_decision(numbers))
        if not numbers or not numbers.title:
            return _no_steps(decisions, [NOTE_NO_TITLE])
        step = ZapStep(
            kind="add_section",
            title=f'Add section: "{numbers.title}"',
            detail="an empty section",
            args=ZapAddSectionArgs(
                dashboard_id=board.id, section={"title": numbers.title}
            ).model_dump(),
        )
        return _plan(step, decisions)

    # Checks that need no decider call.
    if action == "rename":
        decisions.append(_title_decision(numbers))
        if not numbers or not numbers.title:
            return _no_steps(decisions, [NOTE_NO_TITLE])
    if action == "change_period" and requested is None:
        return _no_steps(decisions, [NOTE_NO_PERIOD])
    found = targets(board, action, current)
    if not found:
        return _no_steps(
            decisions,
            [
                NOTE_NO_ANALYSIS
                if action == "change_period" and board.widget_items
                else NOTE_NOTHING.get(action, NOTE_NO_TARGET)
            ],
        )
    if action == "move" and not board.section_items:
        if all(t.widget and t.widget.section_id is None for t in found):
            return _no_steps(decisions, [NOTE_NO_SECTIONS])

    # Decider call 2: the target, and the other choices of the action.
    by_key = {t.key: t for t in found}
    second: dict[str, Question] = {
        "target": Question(
            o.TARGET_INSTRUCTIONS[action] + o.TARGET_RULES,
            {**{t.key: t.option for t in found}, o.NONE: o.TARGET_NONE},
        )
    }
    if action == "move":
        second["destination"] = Question(
            o.DESTINATION_INSTRUCTIONS,
            {
                **{
                    f"s{i + 1}": f'Section "{s.title}"'
                    for i, s in enumerate(board.section_items)
                },
                "top": o.DESTINATION_TOP,
                o.NONE: "A place that is not on the dashboard",
            },
        )
    if action == "resize":
        second["size"] = Question(o.SIZE_INSTRUCTIONS, dict(o.SIZES))
    answers = await ask(state_text, second)
    answers = {k: v for k, v in answers.items() if k in second}
    for name, answer in answers.items():
        decisions.append(_decision(name, second[name], answer))

    target_answer = answers.get("target")
    target = by_key.get(target_answer.choice) if target_answer else None
    if target is None:
        return _no_steps(decisions, [NOTE_NO_TARGET])
    if action == "move":
        assert target.widget is not None
        return _move(board, target, answers.get("destination"), decisions)
    if action == "resize":
        assert target.widget is not None
        return _resize(board, target, answers.get("size"), decisions)
    if action == "rename":
        assert numbers is not None and numbers.title
        return _rename(board, target, numbers.title, decisions)
    # change_period
    assert target.widget is not None and requested is not None
    return await _change_period(board, area, target, requested, decisions)


def _move(board, target, answer, decisions) -> ZapPlan:
    widget: BoardWidget = target.widget
    if answer is None or answer.choice == o.NONE:
        return _no_steps(decisions, [NOTE_NO_DESTINATION])
    if answer.choice == "top":
        section = None
    else:
        section = board.section_items[int(answer.choice[1:]) - 1]
    section_id = section.id if section else None
    where = f'section "{section.title}"' if section else "the top level"
    if widget.section_id == section_id:
        return _no_steps(
            decisions,
            [f'{widget.kind} "{widget.title}" is already in {where}.'],
        )
    step = ZapStep(
        kind="move",
        title=f'Move: {widget.kind} "{widget.title}"',
        detail=f"to {where}",
        args=ZapMoveArgs(
            dashboard_id=board.id,
            widget_id=widget.id,
            widget_label=target.label,
            destination_label=where,
            patch={"section_id": section_id},
            undo_patch={
                "section_id": widget.section_id,
                "position": widget.position,
            },
        ).model_dump(),
    )
    return _plan(step, decisions)


def _resize(board, target, answer, decisions) -> ZapPlan:
    widget: BoardWidget = target.widget
    if answer is None or answer.choice not in SIZE_LABELS:
        return _no_steps(decisions, [NOTE_NO_TARGET])
    size = answer.choice
    if widget.size == size:
        return _no_steps(
            decisions,
            [
                f'{widget.kind} "{widget.title}" is already '
                f"{SIZE_LABELS[size]}."
            ],
        )
    step = ZapStep(
        kind="resize",
        title=f'Resize: {widget.kind} "{widget.title}"',
        detail=f"{SIZE_LABELS[size]} (was {SIZE_LABELS[widget.size]})",
        args=ZapResizeArgs(
            dashboard_id=board.id,
            widget_id=widget.id,
            widget_label=target.label,
            size=size,
            patch={"config": {**widget.config, "size": size}},
            undo_patch={"config": dict(widget.config)},
        ).model_dump(),
    )
    return _plan(step, decisions)


def _rename(board, target, title, decisions) -> ZapPlan:
    target_type: Literal["dashboard", "section"]
    section_id: Optional[str]
    if target.section is None:
        old, target_type, section_id = board.name, "dashboard", None
        field = "name"
    else:
        old, target_type = target.section.title, "section"
        section_id = target.section.id
        field = "title"
    noun = target_type
    if old == title:
        return _no_steps(
            decisions, [f'The {noun} is already named "{title}".']
        )
    step = ZapStep(
        kind="rename",
        title=f'Rename {noun}: "{old}"',
        detail=f'to "{title}"',
        args=ZapRenameArgs(
            dashboard_id=board.id,
            target_type=target_type,
            section_id=section_id,
            old_title=old,
            title=title,
            patch={field: title},
            undo_patch={field: old},
        ).model_dump(),
    )
    return _plan(step, decisions)


# The config keys of a widget that a new period keeps. The others refer to
# the old charts (`chartIds`, `titles`) or to the old period (`title`).
KEPT_CONFIG = ("size", "default_view", "viewport")


async def _change_period(board, area, target, requested, decisions) -> ZapPlan:
    widget: BoardWidget = target.widget
    analysis = widget.analysis or {}
    dataset_id = analysis.get("dataset_id")
    if not isinstance(dataset_id, int) or dataset_id not in CATALOG:
        return _no_steps(decisions, [NOTE_NO_ANALYSIS])
    context_layer = analysis.get("context_layer")
    canopy_cover = analysis.get("canopy_cover")
    result = await _dataset_args(
        dataset_id, requested[0], requested[1], context_layer, canopy_cover
    )
    dates = (str(result.start_date), str(result.end_date))
    old = (analysis.get("start_date"), analysis.get("end_date"))
    if dates == old:
        return _no_steps(
            decisions,
            [
                f'{widget.kind} "{widget.title}" already shows '
                f"{dates[0]} to {dates[1]}."
            ],
        )
    kept = {k: widget.config[k] for k in KEPT_CONFIG if k in widget.config}
    widget_type: Literal["insight", "map"]
    analyze = None
    if widget.widget_type == "insight":
        analyze = ZapAnalyzeBody(
            aois=[
                ZapAoi(
                    source=area.source,
                    src_id=area.src_id,
                    subtype=area.subtype,
                )
            ],
            dataset_id=dataset_id,
            start_date=dates[0],
            end_date=dates[1],
            context_layer=context_layer,
            canopy_cover=canopy_cover,
        )
        config = {"default_view": "chart", **kept}
        widget_type = "insight"
    else:
        snapshot = dataset_config({"dataset": result.model_dump()})
        if snapshot is None:
            return _no_steps(decisions, [NOTE_NO_ANALYSIS])
        config = {**widget_config("dataset", snapshot, None), **kept}
        widget_type = "map"
    step = ZapStep(
        kind="change_period",
        title=f'New period: {widget.kind} "{widget.title}"',
        detail=(
            f"{_years(*dates)} (was {_years(*old)}) · a new widget; "
            "the old one stays"
        ),
        args=ZapChangePeriodArgs(
            dashboard_id=board.id,
            widget_id=widget.id,
            widget_label=target.label,
            dataset_name=result.dataset_name,
            old_start_date=old[0],
            old_end_date=old[1],
            analyze=analyze,
            widget=ZapPlacedWidgetBody(
                widget_type=widget_type,
                config=config,
                # No position: the new widget goes to the end of the
                # section of the old one, so no widget moves.
                section_id=widget.section_id,
            ),
        ).model_dump(),
    )
    return _plan(step, decisions)
