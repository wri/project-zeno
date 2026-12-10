"""The E2B sandbox executor parts that run without E2B."""

import io
import json

import pandas as pd
import pytest

from src.agent.datasets.handlers import analytics_handler as ah
from src.agent.subagents.analyst.code_executors import factory
from src.agent.subagents.analyst.code_executors.base import (
    CodeActPart,
    PartType,
)
from src.agent.subagents.analyst.code_executors.gemini_executor import (
    GeminiCodeExecutor,
)
from src.agent.subagents.analyst.code_executors.sandbox_executor import (
    LOAD_RULE,
    PullRef,
    SandboxCodeExecutor,
    _setup_cell,
    pull_ref,
)
from src.agent.subagents.analyst.prompts import EXECUTOR_WORKFLOW

URL = "http://analytics.globalnaturewatch.org/v0/land_change/tree_cover_loss/analytics/abc-123"


def _stat(**overrides):
    return {
        "source_url": URL,
        "aoi_id_to_name": {"BRA.14": "Pará"},
        "dataset_id": 4,
        **overrides,
    }


def test_pull_ref_uses_https_and_the_last_path_part_as_id():
    ref = pull_ref(_stat())

    assert ref == PullRef(
        pull_id="abc-123",
        url="https://analytics.globalnaturewatch.org/v0/land_change/tree_cover_loss/analytics/abc-123",
        names={"BRA.14": "Pará"},
        lgms=False,
    )


def test_pull_ref_is_none_for_inline_data():
    assert pull_ref(_stat(data={"aoi_id": ["x"]})) is None
    assert pull_ref({"data": {"aoi_id": ["x"]}}) is None


def _load(raw, ref, monkeypatch=None):
    """Run the setup cell locally and load one pull from a fake response."""
    ns: dict = {}
    exec(_setup_cell([(ref, "name")]), ns)  # noqa: S102 - our own generated code

    class _Resp(io.BytesIO):
        pass

    ns["_urlreq"].urlopen = lambda req, timeout: _Resp(
        json.dumps({"data": {"result": raw}}).encode()
    )
    return ns["load_pull"](ref.pull_id)


def test_load_pull_adds_names_and_drops_constant_columns():
    raw = {
        "aoi_id": ["BRA.14", "BRA.14"],
        "aoi_type": ["admin", "admin"],
        "year": [2020, 2021],
        "area_ha": [1.5, 2.0],
    }
    df = _load(raw, pull_ref(_stat()))

    assert list(df.columns) == ["year", "area_ha"]
    assert df["year"].tolist() == [2020, 2021]


def test_load_pull_keeps_the_name_column_when_names_differ():
    raw = {"aoi_id": ["BRA.14", "BRA.15"], "area_ha": [1.0, 2.0]}
    ref = PullRef("p", "https://h/p", {"BRA.14": "Pará", "BRA.15": "Paraná"})

    df = _load(raw, ref)

    assert df["name"].tolist() == ["Pará", "Paraná"]


def test_load_pull_merges_lgms_sections_like_the_agent():
    raw = {
        "vegetation": {
            "aoi_id": ["BRA"],
            "aoi_type": ["admin"],
            "year": [2020],
            "land_state_class": ["forest"],
        },
        "mineral_soil": {
            "aoi_id": ["BRA"],
            "aoi_type": ["admin"],
            "year": [2020],
        },
    }
    expected = pd.DataFrame(
        ah.merge_lgms_sections(json.loads(json.dumps(raw)))
    )
    expected = expected.drop(columns=expected.columns[expected.nunique() == 1])

    df = _load(raw, PullRef("p", "https://h/p", {}, lgms=True))

    pd.testing.assert_frame_equal(df, expected)


def test_adapt_workflow_swaps_only_the_read_csv_rule():
    executor = SandboxCodeExecutor.__new__(SandboxCodeExecutor)

    out = executor.adapt_workflow(EXECUTOR_WORKFLOW)

    assert 'input_file_{i}.csv")` to load' not in out
    assert out.count(LOAD_RULE) == 1
    assert len(out.split("\n")) == len(EXECUTOR_WORKFLOW.split("\n"))


def test_rewrite_turns_load_pull_into_the_input_file_form():
    inputs = [
        (PullRef("aaa", "https://h/aaa"), "A"),
        (PullRef("bbb", "https://h/bbb"), "B"),
    ]
    parts = [
        CodeActPart(
            type=PartType.CODE_BLOCK,
            content="df = load_pull('bbb')\nx = load_pull(\"zzz\")",
        ),
        CodeActPart(
            type=PartType.EXECUTION_OUTPUT, content='load_pull("aaa")'
        ),
    ]

    out = SandboxCodeExecutor._rewrite(parts, inputs)

    assert (
        out[0].content
        == 'df = pd.read_csv("input_file_1.csv")\nx = load_pull("zzz")'
    )
    assert out[1].content == 'load_pull("aaa")'


def test_file_references_list_pulls_and_files_by_position():
    executor = SandboxCodeExecutor.__new__(SandboxCodeExecutor)
    inputs = [
        (PullRef("aaa", "https://h/aaa"), "A"),
        (pd.DataFrame({"x": [1]}), "B"),
    ]

    assert executor.build_file_references(inputs) == (
        '- load_pull("aaa") → A\n- input_file_1.csv → B'
    )


def test_factory_picks_the_executor_from_the_setting(monkeypatch):
    monkeypatch.setattr(
        "src.agent.subagents.analyst.code_executors.gemini_executor.genai.Client",
        lambda *a, **kw: object(),
    )
    monkeypatch.setattr(factory.AgentSettings, "code_executor", "gemini")
    assert isinstance(factory.make_code_executor(), GeminiCodeExecutor)

    monkeypatch.setattr(factory.AgentSettings, "code_executor", "nope")
    with pytest.raises(ValueError, match="CODE_EXECUTOR"):
        factory.make_code_executor()
