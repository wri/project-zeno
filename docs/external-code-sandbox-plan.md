# Plan: run analysis code in an external sandbox, so that any model can write it

Status: 2026-12-18. Steps 1 to 5 are done (PR #956). The sandbox executor is off by default (`CODE_EXECUTOR=gemini`).

## 1. Goal

Today only Gemini can write the analysis code of `generate_insights`. The Gemini API runs the code in its own sandbox. No other model has this sandbox.

This plan replaces the Gemini sandbox with an external sandbox service. Then any model in `MODEL_REGISTRY` can write the code, for example `or:qwen4-35b-a3b`. The Gemini path stays as an option.

Why:

- **Cost.** Production uses Gemini 3 Flash for the code (`CODING_MODEL: "gemini-3-flash-preview"` in `project-zeno-deploy/helm/zeno/values.yaml`, staging and production). In the spike, one executor call cost $0.036 with Gemini 3 Flash in its own sandbox. Gemini 3 Flash on E2B cost $0.012, and Qwen4-35B-A3B on E2B cost $0.0024, sandbox included. The executor is now the largest cost when the agent runs on an open model.
- **One provider.** With the change, a deployment can run the agent without Gemini, except for the decision model (see section 9).
- **Model choice.** We can test and change the coding model the same way as `MODEL` and `SMALL_MODEL`.
- **No file upload.** The sandbox gets the data from the analytics API itself. The agent does not fetch the data or send CSV files.

## 2. How the code executor works now

Files: `src/agent/subagents/analyst/code_executors/gemini_executor.py`, `src/agent/subagents/analyst/tool.py` (`prepare_dataframes`, `_resolve_charts`, `replace_csv_paths_with_urls`), `src/agent/subagents/analyst/prompts.py` (`EXECUTOR_WORKFLOW`).

1. `prepare_dataframes` fetches each pull from the analytics API (`source_url`), adds the area names (`aoi_id_to_name`), merges the LGMS sections, and drops constant columns. The prompt names the results `input_file_{i}.csv`.
2. `GeminiCodeExecutor.execute` sends one `generate_content` request: the prompt, each CSV as `inline_data`, and the `ToolCodeExecution` tool. `CODING_MODEL` goes directly to the `google.genai` SDK. It does not use the model registry.
3. Gemini writes code, runs it, reads the output and writes more code, all in one request.
4. The code saves `chart_data.csv` and `insight.json`. Gemini returns them as `inline_data` parts.
5. `_parse_response` makes an `ExecutionResult`: `parts` (text, code, output), `chart_data`, `insight` (`MultiChartInsight`), `error`.
6. `_resolve_charts` changes `input_file_{i}.csv` in the code to the source URLs (`replace_csv_paths_with_urls`), records the pulls that the code read, and makes the charts. The text stage (`InsightTextGenerator`) then writes the insight text with `SMALL_MODEL`.

How often the executor runs: in the Qwen4 full BENCHMARK run (807 attempts), `generate_insights` was called with `chart="custom"` 94 times. A `chart="standard"` call also uses the executor when no curated chart fits.

## 3. Design

### 3.1 A model loop, a sandbox, and data from the analytics API

The Gemini request does two jobs: it is the model and it is the sandbox. The new executor does these jobs in two parts:

- **Model loop.** A LangChain model from the registry, with one tool, `run_python(code: str)`. The loop sends the prompt, runs each tool call in the sandbox, and returns the output to the model. It stops when the model replies with no tool call.
- **Sandbox session.** One E2B session for each `generate_insights` call, with a stateful Python kernel. The session can reach only the analytics API host.

The agent does not fetch the data. It sends the sandbox the pull IDs (the UUID at the end of each `source_url`) and the dataset path of each pull. A setup cell defines one helper:

```python
df = load_pull("8364c4f0-cd72-5636-b0ad-97e1d8...")
```

`load_pull` fetches `https://analytics.globalnaturewatch.org/<path>/<id>`, takes `["data"]["result"]`, and does the same steps as `prepare_dataframes` now: area names, the LGMS merge, and constant columns. The prompt lists one `load_pull("<id>")` line for each pull, with the same display name as now.

```
SandboxCodeExecutor.execute(prompt, pulls)
  session = sandbox.start(allow_out=[analytics host])   # starts while the prompt is built
  session.run(setup_cell(pulls))                         # defines load_pull, the id → path map, the area names
  loop (max 8 tool calls):
      reply = model.invoke(messages)
      for call in reply.tool_calls:
          out = session.run(call.code, timeout=30 s)
          messages += ToolMessage(truncate(out.stdout + out.error, 4,000 characters))
  chart_data = session.read_file("chart_data.csv")
  insight    = session.read_file("insight.json")
  if one is missing or not valid: send the error to the model, one more turn
  session.close()
  return ExecutionResult(parts=..., chart_data=..., insight=..., error=...)
```

The parts map to the current `CodeActPart` types: the model text is `TEXT_OUTPUT`, the `run_python` argument is `CODE_BLOCK`, and the kernel output is `EXECUTION_OUTPUT`.

A new feature: when a file is missing or not valid, the loop tells the model and gives it one more turn. The Gemini path cannot do this.

### 3.2 Changes in the code that calls the executor

- `prepare_dataframes` is not called on the sandbox path. A new function makes the pull list (ID, path, area names, display name) from `statistics`. This removes the agent-side fetch for the executor.
- The `load_pull` steps must stay the same as the agent-side steps. Put the area-name, LGMS and constant-column steps in one module with no imports from `src`, and use its source text for the setup cell. A unit test runs both on the same raw result and compares them.
- `replace_csv_paths_with_urls` and the "pulls that the code read" record look for `input_file_{i}.csv`. On the sandbox path, look for the pull IDs in the code. For the code that users see, change `load_pull("<id>")` to a self-contained fetch from the source URL, as the current swap does for `read_csv`.
- Pulls with inline data (old threads) have no source URL. For these, write a CSV file into the sandbox, as now.

### 3.3 Interfaces

In `code_executors/`:

```python
class CodeExecutor(Protocol):
    async def execute(self, prompt: str, pulls) -> ExecutionResult: ...

class Sandbox(Protocol):
    async def start(self, allow_hosts: list[str]) -> "SandboxSession": ...

class SandboxSession(Protocol):
    async def run(self, code: str, timeout_s: float) -> RunOutput: ...  # stdout, stderr, error
    async def write_file(self, name: str, data: bytes) -> None: ...      # old threads only
    async def read_file(self, name: str) -> bytes | None: ...
    async def close(self) -> None: ...
```

- `GeminiCodeExecutor` gets the `CodeExecutor` interface and keeps the CSV path.
- `SandboxCodeExecutor(model, sandbox)` is the new executor.
- Sandbox implementations: `E2BSandbox`, and `LocalSandbox` for tests. `LocalSandbox` runs a Jupyter kernel in a subprocess. It is not a security boundary.

### 3.4 Configuration

| Variable | Values | Default |
|---|---|---|
| `CODE_EXECUTOR` | `gemini`, `sandbox` | `gemini` |
| `CODING_MODEL` | With `gemini`: a Gemini model ID, as now. With `sandbox`: a registry slug, for example `or:qwen4-35b-a3b` or `gemini-flash`. | as now |
| `CODING_FALLBACK_MODELS` | Same rule as `CODING_MODEL` | as now |
| `SANDBOX_PROVIDER` | `e2b`, `local` | none (required with `sandbox`) |
| `E2B_API_KEY` | secret (SSM) | none |
| `SANDBOX_CELL_TIMEOUT_S`, `SANDBOX_SESSION_TIMEOUT_S`, `SANDBOX_MAX_TOOL_CALLS` | numbers | 30, 120, 8 |

Do a check at startup: with `CODE_EXECUTOR=sandbox`, `CODING_MODEL` must be in the registry and `SANDBOX_PROVIDER` must be set.

### 3.5 Prompt

`EXECUTOR_WORKFLOW` stays, with one change on the sandbox path: the rule "load with `pd.read_csv("input_file_{i}.csv")`" becomes "load each pull with `load_pull("<pull id>")`". Add a short system note: run each step with `run_python`, variables stay defined, load data only with `load_pull`, stop after the two files are saved. The spike used this prompt with no other change.

### 3.6 Network and the analytics API token

- The session allows only `analytics.globalnaturewatch.org` (`allow_out`) and denies all other traffic (`deny_out: 0.0.0.0/0`).
- The analytics API token (`WRI_BEARER_TOKEN`) must not go into the sandbox, because model-written code can read the sandbox. If the API needs the token, add the `Authorization` and `X-environment` headers with an E2B proxy rule (`network.rules`). The proxy adds the header outside the sandbox.
- The proxy adds headers over **https only**. The stored `source_url` values use `http://`, so `load_pull` must use `https://`.
- With a proxy rule, E2B holds the token. Decide if this is acceptable, or use a separate token with read access only.

### 3.7 Tracing

The model calls go through LangChain, so Langfuse records them with no new code. Add one span for each sandbox session: start time, number of cells, run time, errors.

## 4. Spike results (2026-12-10)

Full report and scripts: `~/bench-runs/sandbox-spike/REPORT.md` (local, not committed).

Method: 10 executor cases from the Qwen4 full BENCHMARK run, replayed through the real `Analyst._resolve_charts` with a spike executor in place of `GeminiCodeExecutor`. One case (`ch-mon-027`) asks for the current month, has an empty pull and fails on all executors, so 9 cases are counted. Prices are for paid accounts: Gemini paid-tier token prices, Qwen4 charged cost from the OpenRouter generation records, E2B Pro per-second rates for the default 2 vCPU / 2 GiB sandbox ($0.000037 for each second).

| Executor | Correct (of 9) | Median / max time | Cost for each executor call |
|---|---|---|---|
| Gemini 3.1 Pro, Gemini sandbox (code default, production fallback) | 9 | 22.5 s / 36.0 s | $0.126 |
| **Gemini 3 Flash, Gemini sandbox (production now)** | 7 | 20.8 s / 35.4 s | $0.036 |
| Gemini 3 Flash, E2B, analytics API | 9 | 12.9 s / 15.6 s | $0.012 |
| Qwen4-35B-A3B, E2B, CSV files | 8 (1 more chart fault) | 18.9 s / 40.1 s | $0.0027 |
| Qwen4-35B-A3B, E2B, analytics API | 8 | 16.7 s / 41.8 s | $0.0024 (sandbox $0.0007) |

- "Correct" means a valid chart with the same numbers as Gemini 3.1 Pro, or numbers that we recomputed from the pull.
- Qwen4 failed `ch-causal-027` in both modes. It left out the district "Madre de Dios" (second largest). In CSV mode it also put two countries into each of two pie charts (`ch-comp-124`).
- The analytics-API mode worked on all cases and was a little faster than the CSV mode.
- Gemini 3 Flash costs 3 times more in its own sandbox than in our loop. The Gemini sandbox sends the code and its output back to the model as input tokens, and Gemini thinks between cells.
- E2B: start 0.3 to 0.8 s, 0.2 s for each later cell. Host allowlist tested: the analytics API works, other hosts are blocked. Proxy header rule tested with a dummy value over https.
- AWS AgentCore Code Interpreter (built-in, us-east-1): start 1.2 s, 0.2 s for each cell, network off by default. A one-host allowlist was not tested, and it is not known if the built-in interpreter supports it.
- For each 1,000 executor calls: Gemini 3 Flash in its sandbox (production now) about $36, Gemini 3 Flash on E2B about $12, Qwen4 on E2B about $2.40. Against production, Qwen4 on E2B costs about 1/15, and Gemini 3 Flash on E2B about 1/3. The E2B Pro plan also has a monthly fee (about $150 a month from third-party sources; not verified).

- Against production (Gemini 3 Flash in its own sandbox, 7 of 9), both sandbox options were as good or better on these 9 cases: Gemini 3 Flash on E2B 9 of 9, Qwen4 on E2B 8 of 9. The sample is small.

Decision: **use E2B** for the next steps. The one-host allowlist and the header rule work now. Keep AgentCore as an alternative if the data must stay in AWS (open question 1).

## 5. Risks

| Risk | What we do |
|---|---|
| An open model writes worse analysis code than Gemini Pro. Qwen4 made 1 analysis error in 9 spike cases. | The evaluation in section 6 measures this. Keep Gemini as the default until the evaluation passes. |
| The model loops. | `SANDBOX_MAX_TOOL_CALLS`, session time limit, cell time limit. In the spike, Qwen4 used at most 7 cells. |
| Large output fills the context. | Truncate each tool result (4,000 characters). Tell the model that the output was truncated. |
| Longer tail latency (Qwen4 up to 42 s in the spike). | Measure in the evaluation. Start the session while the prompt is built. |
| `load_pull` and `prepare_dataframes` give different tables. | One shared module, and a unit test that compares them (section 3.2). |
| The analytics API is slow or down. The fetch is now in the sandbox. | Same as now for the agent-side fetch: the cell fails, and the model gets the error. Set a 30 s timeout in `load_pull`. |
| E2B is down. | Fall back to `CODE_EXECUTOR=gemini` on a sandbox start error, if Gemini is configured. |
| The token gets into the sandbox. | Never pass it as code, file or environment variable. Use only the proxy rule (section 3.6). |
| The E2B microVM metadata service (`169.254.169.254`, Firecracker MMDS) is reachable with "deny all". | It is E2B's own service and returns 401 with no token. It is not our AWS metadata. Low risk. Ask E2B to confirm. |
| Pandas version in the sandbox (2.2.3) differs from ours. | Use a custom E2B template with pinned versions. |

## 6. Evaluation

Use the eval branch (`eval/openrouter-model-sweep`) and the gold harness.

1. **Executor subset.** The BENCHMARK questions that used the code executor in the Qwen4 full run.
2. **Runs on the subset, 3 attempts each:**
   - A: Gemini executor, `CODING_MODEL=gemini-3-flash-preview` (production now).
   - B: sandbox executor, `CODING_MODEL=gemini-flash`.
   - C: sandbox executor, `CODING_MODEL=or:qwen4-35b-a3b`.
3. **Measure:** North Star, the `analysis` failure mode, executor errors, cells for each session, executor latency (median and 90th percentile), cost for each executor call.
4. **Full BENCHMARK** with C, if C is near A on the subset. Compare it with the Qwen4 run of 2026-12-10 (North Star 80.3%).

A first, smaller change is possible: B alone (Gemini 3 Flash on E2B) keeps the same model as production and costs about 1/3.

Pass rule (proposal): C is not more than 2 points below A on the North Star of the subset, has no more executor errors than A, and its 90th-percentile executor latency is not more than 10 s above A.

## 7. Steps

1. ~~Spike~~ (done 2026-12-10, section 4).
2. **Interface refactor (no change in behavior).** Add `CodeExecutor` and `make_code_executor()`. Make `_resolve_charts` use the factory. Unit tests in `tests/unit` show that the Gemini path does not change.
3. ~~**Shared pull preparation.**~~ (done, `src/agent/datasets/pull_table.py`) Move the area-name, LGMS and constant-column steps into one module that both `prepare_dataframes` and the `load_pull` setup cell use. Unit test that compares the two.
4. ~~**`SandboxCodeExecutor` and `LocalSandbox`.**~~ (done; the local session is in the tests only) The loop, the limits, the file checks, the retry turn, the pull list and the pull-ID swap for the code that users see. Unit tests with `LocalSandbox` and a fake model.
5. **`E2BSandbox`.** ~~Network allowlist, proxy header rule, settings~~ (done). Not done: SSM secret for `E2B_API_KEY` in Terraform, and the Langfuse span for the session.
6. **Evaluation** (section 6) on the eval branch.
7. **Rollout.** Turn on in staging with `CODE_EXECUTOR=sandbox`. Gemini stays the default in production until a decision.

Each step is one PR. The PR title starts with the Jira key.

## 8. Out of scope

- The curated chart path (`curated_first.py`). It does not run code.
- The text stage. It already uses `SMALL_MODEL` from the registry.
- More packages in the sandbox (for example geopandas).

## 9. Open questions

1. Can we use E2B (a new vendor), or must the sandbox stay in AWS? If it must stay in AWS, test if AgentCore can allow one host.
2. The analytics API now needs `WRI_BEARER_TOKEN` for a GET of a pull result. The sandbox executor gives the token to the E2B proxy rule, so E2B holds it. Is this acceptable, or do we need a separate token with read access only?
3. The decision model (Gemini Decision 1) also uses Gemini. Is a deployment with no Gemini at all a goal? If yes, that needs its own plan.
