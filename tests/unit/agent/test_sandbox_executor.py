"""The sandbox code executor, with a local session in place of E2B."""

import contextlib
import io
import json
import urllib.error
import urllib.request

import pandas as pd
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from src.agent.config import AgentSettings
from src.agent.datasets.handlers import analytics_handler
from src.agent.datasets.pull_table import enrich_pull, merge_lgms_sections
from src.agent.subagents.analyst import tool as analyst_tool
from src.agent.subagents.analyst.code_executors import factory
from src.agent.subagents.analyst.code_executors.base import (
    CodeActPart,
    PartType,
    PullRef,
)
from src.agent.subagents.analyst.code_executors.sandbox import CellOutput
from src.agent.subagents.analyst.code_executors.sandbox_executor import (
    LOAD_RULE,
    SandboxCodeExecutor,
    _session_hosts,
    setup_cell,
    show_input_files,
)
from src.agent.subagents.analyst.prompts import (
    CSV_LOAD_RULE,
    EXECUTOR_WORKFLOW,
    executor_workflow,
)

URL = "http://analytics.globalnaturewatch.org/v0/land_change/tree_cover_loss/analytics/abc-123"

INSIGHT = {
    "charts": [
        {"title": "Loss", "chart_type": "bar", "x_axis": "year", "y_axis": "v"}
    ]
}
WRITE_OUTPUTS = (
    'pd.DataFrame({"year": [2020], "v": [1.0]}).to_csv("chart_data.csv", index=False)\n'
    f"open('insight.json', 'w').write({json.dumps(json.dumps(INSIGHT))})"
)


class LocalSession:
    """Runs cells with exec() in one namespace, in a temporary directory.

    For tests only: it is not a security boundary.
    """

    def __init__(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        self.ns: dict = {"pd": pd}
        self.cells: list[str] = []
        self.closed = False
        self.hosts: dict | None = None

    async def run(self, code, timeout_s):
        self.cells.append(code)
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                # The fake stands in for the sandbox, so it runs the cell.
                exec(code, self.ns)  # noqa: S102  # nosec B102
        except Exception as e:  # noqa: BLE001
            return CellOutput(out.getvalue(), f"{type(e).__name__}: {e}")
        return CellOutput(out.getvalue())

    async def write_file(self, name, content):
        with open(name, "w") as f:
            f.write(content)

    async def read_file(self, name):
        with open(name) as f:
            return f.read()

    async def close(self):
        self.closed = True


class ScriptedModel:
    """A chat model that returns the given replies in order."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen: list[list] = []

    def bind_tools(self, tools):
        return self

    def with_retry(self, **kwargs):
        return self

    async def ainvoke(self, messages):
        self.seen.append(list(messages))
        return self.replies.pop(0) if self.replies else _code("print(1)")


def _code(code: str, call_id: str = "c1") -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"name": "run_python", "args": {"code": code}, "id": call_id}
        ],
    )


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setattr(AgentSettings, "coding_model", "gemini-flash")
    monkeypatch.setattr(AgentSettings, "coding_fallback_models", "")
    monkeypatch.setattr(AgentSettings, "sandbox_max_tool_calls", 3)


@pytest.fixture
def session(tmp_path, monkeypatch):
    return LocalSession(tmp_path, monkeypatch)


def _executor(session, *replies) -> tuple[SandboxCodeExecutor, ScriptedModel]:
    model = ScriptedModel(*replies)

    async def start(hosts, timeout_s):
        session.hosts = hosts
        return session

    return SandboxCodeExecutor(model=model, start_session=start), model


def _stat(**overrides):
    return {
        "source_url": URL,
        "aoi_id_to_name": {"BRA.14": "Pará", "BRA.15": "Paraná"},
        "aoi_names": ["Pará", "Paraná"],
        "dataset_id": 4,
        "dataset_name": "Tree cover loss",
        "start_date": "2020-01-01",
        "end_date": "2021-12-31",
        **overrides,
    }


# --- inputs -------------------------------------------------------------


def test_pull_ref_uses_https_and_the_last_path_part_as_id():
    assert analyst_tool.pull_ref(_stat()) == PullRef(
        pull_id="abc-123",
        url=URL.replace("http://", "https://"),
        names={"BRA.14": "Pará", "BRA.15": "Paraná"},
        lgms=False,
    )


def test_pull_ref_is_none_for_inline_data():
    assert analyst_tool.pull_ref(_stat(data={"aoi_id": ["x"]})) is None


async def test_reference_pulls_fetches_nothing_and_keeps_inline_data():
    inline = _stat(source_url=None, data={"year": [2020, 2021], "v": [1, 2]})
    inputs, source_urls, loaded = await analyst_tool.reference_pulls(
        [_stat(), inline, _stat(source_url=None)]
    )

    assert isinstance(inputs[0][0], PullRef)
    assert inputs[1][0].to_dict("list") == {"year": [2020, 2021], "v": [1, 2]}
    assert inputs[0][1].startswith("Pará, Paraná — Tree cover loss")
    assert source_urls == [URL, None]
    assert loaded == [_stat(), inline]


# --- load_pull ----------------------------------------------------------


class _Response(io.BytesIO):
    def __init__(self, raw):
        super().__init__(json.dumps({"data": {"result": raw}}).encode())


async def _load_pull(session, raw, ref, urlopen=None):
    await session.run(setup_cell([(ref, "name")]), timeout_s=60)
    session.ns["_time"].sleep = lambda s: None
    session.ns["_urlreq"].urlopen = urlopen or (
        lambda request, timeout: _Response(raw)
    )
    return session.ns["load_pull"](ref.pull_id)


@pytest.mark.parametrize("lgms", [False, True])
async def test_load_pull_gives_the_same_table_as_prepare_dataframes(
    session, monkeypatch, lgms
):
    if lgms:
        raw = {
            "vegetation": {
                "aoi_id": ["BRA.14", "BRA.15"],
                "aoi_type": ["admin", "admin"],
                "year": [2020, 2020],
                "land_state_class": ["forest", "forest"],
            },
            "mineral_soil": {
                "aoi_id": ["BRA.14"],
                "aoi_type": ["admin"],
                "year": [2020],
            },
        }
    else:
        raw = {
            "aoi_id": ["BRA.14", "BRA.15", "BRA.14"],
            "aoi_type": ["admin", "admin", "admin"],
            "year": [2020, 2020, 2021],
            "area_ha": [1.5, 2.0, 3.0],
        }
    stat = _stat(
        dataset_id=analytics_handler.LAND_GHG_INVENTORY_ID if lgms else 4
    )

    async def fetch(url):
        return json.loads(json.dumps(raw))

    monkeypatch.setattr(analyst_tool, "fetch_statistics_from_url", fetch)
    [(expected, _)], _, _ = await analyst_tool.prepare_dataframes([stat])

    df = await _load_pull(session, raw, analyst_tool.pull_ref(stat))

    pd.testing.assert_frame_equal(df, expected)
    assert "name" in df.columns
    assert "aoi_type" not in df.columns


def test_the_handler_and_the_sandbox_share_the_lgms_merge():
    assert analytics_handler.merge_lgms_sections is merge_lgms_sections
    assert enrich_pull({"aoi_id": ["a"]}, {"a": "A"}) == {
        "aoi_id": ["a"],
        "name": ["A"],
    }


async def test_load_pull_retries_a_server_error_but_not_a_client_error(
    session,
):
    calls = []

    def failing(code):
        def urlopen(request, timeout):
            calls.append(code)
            if len(calls) == 1 or code == 401:
                raise urllib.error.HTTPError(
                    request.full_url, code, "x", {}, None
                )
            return _Response({"v": [1]})

        return urlopen

    ref = PullRef("p", "https://h/p")
    df = await _load_pull(session, None, ref, failing(503))
    assert calls == [503, 503]
    assert df.to_dict("list") == {"v": [1]}

    calls.clear()
    with pytest.raises(urllib.error.HTTPError):
        await _load_pull(session, None, ref, failing(401))
    assert calls == [401]


# --- prompt and code ----------------------------------------------------


def test_workflow_swaps_only_the_load_rule():
    assert executor_workflow() == EXECUTOR_WORKFLOW
    sandbox = executor_workflow(LOAD_RULE)
    assert CSV_LOAD_RULE not in sandbox
    assert LOAD_RULE in sandbox
    assert sandbox.replace(LOAD_RULE, CSV_LOAD_RULE) == EXECUTOR_WORKFLOW


def test_file_references_list_pulls_and_files_by_position(settings, session):
    executor, _ = _executor(session)
    inputs = [
        (PullRef("aaa", "https://h/aaa"), "A"),
        (pd.DataFrame({"x": [1]}), "B"),
    ]
    assert executor.build_file_references(inputs) == (
        '- load_pull("aaa") → A\n- input_file_1.csv → B'
    )


def test_show_input_files_swaps_known_pulls_in_code_only():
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

    out = show_input_files(parts, inputs)

    assert out[0].content == (
        'df = pd.read_csv("input_file_1.csv")\nx = load_pull("zzz")'
    )
    assert out[1].content == 'load_pull("aaa")'


def test_only_the_analytics_host_gets_the_api_headers(monkeypatch):
    monkeypatch.setenv("WRI_BEARER_TOKEN", "secret")
    monkeypatch.setenv(
        "ANALYTICS_API_BASE_URL", "https://analytics.globalnaturewatch.org"
    )
    hosts = _session_hosts(
        [
            (
                PullRef("a", "https://analytics.globalnaturewatch.org/v0/a"),
                "A",
            ),
            (PullRef("b", "https://other.example/b"), "B"),
            (pd.DataFrame({"x": [1]}), "C"),
        ]
    )
    assert hosts == {
        "analytics.globalnaturewatch.org": {
            "Authorization": "Bearer secret",
            "X-environment": "production",
        },
        "other.example": {},
    }


# --- the model loop -----------------------------------------------------


async def test_execute_runs_the_code_and_reads_the_outputs(
    settings, session, monkeypatch
):
    executor, model = _executor(
        session,
        AIMessage(
            content="Loading.",
            tool_calls=[
                {
                    "name": "run_python",
                    "args": {"code": "df = load_pull('abc-123')"},
                    "id": "c1",
                }
            ],
        ),
        _code(WRITE_OUTPUTS, "c2"),
        AIMessage(content="Done."),
    )
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda request, timeout: _Response({"v": [1]}),
    )
    inputs = [
        (
            PullRef(
                "abc-123", "https://analytics.globalnaturewatch.org/x/abc-123"
            ),
            "A",
        )
    ]

    result = await executor.execute("prompt", inputs)

    assert result.error is None
    assert result.chart_data == [{"year": 2020, "v": 1.0}]
    assert result.insight.charts[0].title == "Loss"
    code = [p.content for p in result.parts if p.type == PartType.CODE_BLOCK]
    assert code[0] == 'df = pd.read_csv("input_file_0.csv")'
    texts = [p.content for p in result.parts if p.type == PartType.TEXT_OUTPUT]
    assert texts == ["Loading.", "Done."]
    assert session.closed
    assert list(session.hosts) == ["analytics.globalnaturewatch.org"]


async def test_inline_inputs_are_written_as_files(settings, session):
    executor, _ = _executor(
        session,
        _code('print(pd.read_csv("input_file_0.csv")["v"].sum())'),
        _code(WRITE_OUTPUTS, "c2"),
        AIMessage(content="Done."),
    )

    result = await executor.execute(
        "prompt", [(pd.DataFrame({"v": [1, 2]}), "A")]
    )

    outputs = [
        p.content for p in result.parts if p.type == PartType.EXECUTION_OUTPUT
    ]
    assert outputs[0].strip() == "3"
    assert session.hosts == {}


async def test_a_missing_file_gets_one_retry_turn(settings, session):
    executor, model = _executor(
        session,
        AIMessage(content="Done, I think."),
        _code(WRITE_OUTPUTS),
        AIMessage(content="Now done."),
    )

    result = await executor.execute("prompt", [])

    assert result.chart_data and result.insight
    retry = model.seen[1][-1]
    assert isinstance(retry, HumanMessage)
    assert "chart_data.csv is missing" in retry.content


async def test_the_retry_turn_happens_once(settings, session):
    executor, model = _executor(
        session, AIMessage(content="No."), AIMessage(content="Still no.")
    )

    result = await executor.execute("prompt", [])

    assert result.error is None
    assert result.chart_data is None and result.insight is None
    assert len(model.seen) == 2


async def test_a_model_that_never_stops_is_cut_off(settings, session):
    executor, model = _executor(session)  # always calls run_python

    result = await executor.execute("prompt", [])

    assert len(model.seen) == executor.max_model_calls
    assert len(session.cells) == 1 + executor.max_tool_calls  # setup + cells
    limit = [
        p.content
        for p in result.parts
        if p.type == PartType.EXECUTION_OUTPUT and "limit reached" in p.content
    ]
    assert limit
    assert session.closed


async def test_a_cell_error_goes_back_to_the_model(settings, session):
    executor, model = _executor(
        session,
        _code("1 / 0"),
        _code(WRITE_OUTPUTS, "c2"),
        AIMessage(content="ok"),
    )

    await executor.execute("prompt", [])

    tool_reply = model.seen[1][-1]
    assert "ZeroDivisionError" in tool_reply.content


async def test_a_failed_setup_returns_an_error_and_closes(settings, session):
    executor, _ = _executor(session)

    async def broken(code, timeout_s):
        return CellOutput("", "SyntaxError: bad")

    session.run = broken

    result = await executor.execute("prompt", [])

    assert result.error == "Sandbox setup failed: SyntaxError: bad"
    assert session.closed


async def test_a_failed_start_returns_an_error(settings):
    async def start(hosts, timeout_s):
        raise RuntimeError("no sandbox")

    executor = SandboxCodeExecutor(model=ScriptedModel(), start_session=start)

    result = await executor.execute("prompt", [])

    assert result.error == "Sandbox: no sandbox"


# --- setup --------------------------------------------------------------


def test_unknown_fallback_models_are_rejected(settings, monkeypatch):
    monkeypatch.setattr(
        AgentSettings, "coding_fallback_models", "gemini-2.5-pro"
    )
    with pytest.raises(ValueError, match="Unknown fallback model"):
        SandboxCodeExecutor(model=ScriptedModel())


def test_factory_returns_the_sandbox_executor(settings, monkeypatch):
    monkeypatch.setattr(AgentSettings, "code_executor", "sandbox")
    assert isinstance(factory.make_code_executor(), SandboxCodeExecutor)

    monkeypatch.setattr(
        AgentSettings, "coding_model", "gemini-3.1-pro-preview"
    )
    with pytest.raises(ValueError, match="CODING_MODEL"):
        factory.make_code_executor()
