# Selection IDs plan: the analysis chain behind MCP, with no agent state

Status: spike built and checked locally (2026-12-10). Backend branch
`feat/selection-ids`, frontend branch `feat/tool-artifacts` (project-zeno-next).
Not for merge as one change. The "Path to production" section gives the split.

## Goal

- The four tools of the analysis chain (`pick_aoi`, `pick_dataset`, `pull_data`,
  `generate_insights`) are MCP tools. Any MCP client can call them.
- The in-app agent calls the same MCP tools as an MCP client, with the same
  HTTP requests as an external client. The requests go to the API's own `/mcp`
  app in the same process, with no network hop.
- The tools pass the selection to each other as IDs that the model copies. No
  tool reads or writes agent state.
- The MCP tools can write to the database (statistics, insights). This is not
  agent state.
- The frontend gets what it shows from the tool result (the `ToolMessage`
  artifact), not from state keys.

## Non-goals

- No change to the selection logic of `pick_aoi` or `pick_dataset`. Only the
  inputs and the outputs change.
- No change to how the frontend sends UI selections (`ui_context`) to the API.
- No new agent runtime. The agent stays a LangChain `create_agent` graph.

## Design

### Flow of one turn

1. The model calls `pick_aoi`. The result text gives the `aoi_ids` and the
   selection name. The artifact gives the `aoi_selection` for the map.
2. The model calls `pick_dataset` with the `aoi_ids`. The result text gives the
   `dataset_ref`. The artifact gives the `dataset` for the map.
3. The model calls `pull_data` with the `aoi_ids`, the `dataset_ref` and the
   dates. The tool stores the pull (`StatisticsOrm`). The result text gives the
   `statistics_id`.
4. The model calls `generate_insights` with the `statistics_ids`. The tool loads
   the pulls from the database and stores the insight. The artifact gives the
   charts.

In a later turn, the model gets the current IDs from the session block of the
prompt (see "Current selection"). It does not call `pick_aoi` again for the
same area.

### IDs

| ID | Form | Example | Resolved by |
|---|---|---|---|
| AOI | `<source>:<src_id>`, split on the first colon | `gadm:BRA.14_1` | `resolve_aois` (one query on `aois`; a custom area must belong to the caller) |
| Dataset | `<dataset_id>` with optional `;key=value` parts | `4;context_layer=primary_forest;canopy_cover=30` | `parse_dataset_ref` (checks each part against the catalog) |
| Pull | the `StatisticsOrm` UUID | `5390355d-...` | `load_statistics` (refuses pulls of other users) |

Code: `src/agent/selection_refs.py`, `src/api/repositories/statistics_reader.py`.
The dates are not part of the dataset ID. `pull_data` takes `start_date` and
`end_date`.

`generate_insights` gets the dataset instructions from the catalog, by the
dataset of the latest pull. Before, it read `state["dataset"]`. This removes a
defect: an analysis of dataset A after a pick of dataset B got the instructions
of B.

### MCP server

- `src/zeno_mcp/server.py`. FastMCP from the `mcp` SDK, mounted on the API at
  `/mcp`. Stateless HTTP with JSON responses. The session manager runs in the
  API lifespan. `ExactMountPath` serves `/mcp` with no redirect to `/mcp/`.
- The tool names and descriptions are the same as the agent used before.
- Each tool returns a `CallToolResult` that it builds itself
  (`src/zeno_mcp/results.py`):
  - `content`: the message for the model, with the IDs.
  - `structuredContent`: the display payload (see "Display payload"), the IDs,
    and `msg_type` (for example `human_feedback`).
  - If a tool returned a dict, the SDK would copy all of it into `content`, and
    the model would read the full payload.
- The caller comes from the request headers (`src/zeno_mcp/caller.py`):

| Header | Use |
|---|---|
| `Authorization: Bearer` | The user. The same check as the REST API (RW token or machine key). |
| `X-Zeno-Thread-Id` | The thread of a stored pull, and the log context. |
| `X-Zeno-Language` | The language of the result text. Default English. |
| `X-Zeno-Profile` | The agent profile, which sets the datasets that the tools can offer. Default: the default profile. Without this, the server would offer the LGMS datasets. |

### Views (MCP Apps)

Each tool names a view in `_meta.ui.resourceUri`. An MCP Apps host (Claude,
ChatGPT) draws the view in a sandboxed iframe in place of the tool text. A host
without MCP Apps shows the text. The views come from wri/project-zeno#873
(`src/zeno_mcp/views/`).

| Tool | View | Shows |
|---|---|---|
| `pick_aoi` | `ui://gnw/areas.html` | Area cards, or the candidates of an ambiguous name. A click on a candidate posts it to the chat. |
| `pick_dataset` | `ui://gnw/datasets.html` | The picked dataset with its catalog details, and the alternatives of a dataset choice. A click on an alternative posts its option to the chat. |
| `pull_data` | `ui://gnw/data.html` | The rows as a table and a quick-look chart (at most 500 rows). |
| `generate_insights` | `ui://gnw/charts.html` | The charts of the insight, with the "curated" label for a curated chart. |

The tools return the shape of the view under `structuredContent.view`
(`src/zeno_mcp/views/payloads.py`). The agent drops `view` before it stores the
artifact, so the rows of a pull do not go into the checkpoint.

Not ported from #873: the dataset catalog list (no `list_datasets` tool), the
chart code view (no `get_chart_code` tool), and the Reproduce panel (the pull
sends no `pull.py`). The scripts and styles of these parts are removed.

A curated-only dataset (`src/agent/datasets/curated_only.py`) sends no rows to
a host, because no model may read its values:

- The data view and the charts view get `withheld: true` and no rows.
- The chart rows go in the result's `_meta` (`zeno/charts_data`), not in
  `structuredContent`. A host does not give `_meta` to its model.
- The agent's interceptor puts the rows back on the artifact, for the frontend.

### Agent as an MCP client

- `src/agent/tools/chain_mcp.py`. `langchain-mcp-adapters` makes the four
  LangChain tools from the tool definitions of the server object in the same
  process. So building the agent makes no network call. The tool calls go to
  the `/mcp` app of the same process through an ASGI transport
  (`httpx.ASGITransport`). Set `ZENO_MCP_URL` to call a server at that URL.
- `fetch_zeno` replaces the four local tools by name. The tool specs stay, for
  the prompt fragments.
- A run without a bearer token (the CLI, the agent tests) keeps the four local
  tools. They call the same tool cores in the same process and write the
  display payload to the state.
- The server turns off the DNS rebinding check of FastMCP. That check accepts
  only a localhost `Host` header, so it refused every call behind the API's
  own host with a 421. The server checks the bearer token of each call.
- One interceptor adds what the server cannot know:
  - the headers above. The bearer token comes from a new context variable that
    the API auth sets (`set_current_bearer`). The token is never logged.
  - for `pick_dataset`: the latest user message, and the current `aoi_ids` if
    the model gives none (some context layers cover only some regions).
- The interceptor converts the result to one `ToolMessage`: `content` is the
  text, `artifact` is the structured content, `response_metadata.msg_type` is
  the `msg_type`. The model sees only `content`.

### Display payload

The artifact has the same keys and shapes as the old state keys
(`DISPLAY_KEYS` in `src/agent/display_state.py`). So the frontend handlers did
not change.

| Tool | Artifact keys |
|---|---|
| `pick_aoi` | `aoi_selection`, `aoi_ids`, or `nudge` |
| `pick_dataset` | `dataset`, `dataset_ref`, `nudge` |
| `pull_data` | `statistics` (one entry), `statistics_id`, `aoi_selection`, `dataset`, `start_date`, `end_date` |
| `generate_insights` | `insight_id`, `insight`, `charts_data`, `codeact_parts`, `follow_up_suggestions`, `analysis_inputs` |

`pull_data` repeats `aoi_selection` and `dataset`, because the model can pass
IDs from an earlier turn. The map then shows what was pulled.

The other tools (`show_imagery`, dashboard tools, `search_blogs`, ...) still
write state. `DisplayArtifactMiddleware` copies their display keys onto their
artifact too, so the frontend can read all tools in the same way.

### Current selection

No state key holds the current selection now. `display_state(state)`
(`src/agent/display_state.py`) finds it in the messages of the thread:

- For each display key, the latest message that has the key gives the value.
- `statistics` and `cited_articles` add up over the thread. An entry with the
  same `id` counts once.
- A UI selection (`aoi_selected`, `dataset_selected`, `daterange_selected`)
  goes on the additional kwargs of its human message (`display`). So it is in
  the correct order with the tool results. `chat.py` also still writes the
  state keys, for old frontends.
- A thread from before this change has no artifacts. It keeps its state keys.
- It reads LangChain messages and their serialized form (Langfuse traces).

Readers that use `display_state`: the session block, `show_imagery`,
`create_dashboard`, `add_to_dashboard`, `update_insight_display`, the dashboard
lookup in `tools/common.py`, `widget_configs`, the GOLD parser
(`langfuse/parse.py`), and the fallback of the local `generate_insights`.

The session block shows the current `aoi_ids` (at most 100), the
`dataset_ref`, and the last five pulls with their `statistics_id`.

### Frontend (project-zeno-next)

- `parseStreamMessage` (`app/lib/parse-stream-message.ts`) reads each display
  key from `kwargs.artifact` first. It unwraps `structured_content`. It uses the
  state key of the event only as a fallback, for old threads.
- Live streaming and replay use the same parser. The artifact is part of the
  message in the checkpoint, so replay needs no backend change.
- No change to the handlers in `app/store/chat-tools/`.

## Checked

- Unit tests: backend `tests/unit` (1,883 passed), frontend `vitest`.
- MCP client: the four tools in sequence against the local API (Pará, tree
  cover loss, 2015 to 2024). Each result has the IDs in the text and the
  payload in `structuredContent`.
- `/api/chat`, two turns on one thread. Turn 1 called the four tools. No tool
  update had a state key. Turn 2 ("only since 2020, all tree cover") used the
  `aoi_ids` from the session block and did not call `pick_aoi`.
- Manual check in the app (local web app and API): map, charts and a dataset
  nudge show correctly.

## Known gaps

| Gap | Effect | Next step |
|---|---|---|
| Progress events | The tools run in another request, so `emit_progress` does not get to the chat stream. The frontend shows the tool call, then the result. | MCP progress notifications, or accept it. |
| The local versions of the four tools are still in the code. | The CLI and the agent tests use them, because they have no bearer token. | Give the CLI a machine key, then remove them. |
| The MCP tools reuse `Geocoder` and `DatasetSelector`, which return a `Command`. `command_result` converts it. | Works, but the cores still know about LangGraph. | Make the cores return plain results. |
| The frontend does not draw the AOIs of a pull. | After a pull with IDs from an earlier turn, the map shows the older selection. | Draw `aoi_selection` in the `pullData` handler. |
| The other tools still write state. | Two ways to get the display values. | Move them to artifacts one at a time. Stop the state writes after the frontend is live. |
| `mcp` is pinned below 2. | `langchain-mcp-adapters` 0.3 imports `mcp.server.fastmcp`, which 2.x removed. | Upgrade both when the adapters support MCP 2. |
| Large subregion selections | Hundreds of `aoi_ids` in the tool calls. Token cost not measured. | Measure with the largest selection that `check_aoi_selection` permits. Use a stored AOI-set ID for that case only if necessary. |
| Each agent tool call is one more request to the `/mcp` app, in the same process. | One more auth check per call. A machine key costs about 250 ms of bcrypt. RW tokens are cached. | Measure the latency in GOLD. |

## Path to production

Each step is one PR that leaves `main` working.

1. IDs: `selection_refs.py`, `aoi_id_to_name` on the pull (migration),
   `load_statistics`, ID arguments on the local tools, the session block.
   The tools still write state.
2. Artifacts: `DisplayArtifactMiddleware` on the backend, the artifact-first
   parser on the frontend. Deploy the frontend before step 4.
3. `display_state`, with all readers moved to it, and the UI selection on the
   human message. No behavior change while the tools still write state.
4. MCP server and the agent as an MCP client. The four tools stop writing state.
5. Remove the local tool versions after the CLI has a token, and the state-key
   fallbacks after old threads are no longer a concern.

A frontend without step 2 reads only the state keys. So do not deploy step 4
before the step 2 frontend is live.

## Risks

| Risk | Mitigation |
|---|---|
| The model copies an ID incorrectly or makes one up. | Resolution fails with a message that names the bad ID. Measure the rate in GOLD. |
| A follow-up ("same for Peru") needs an old `dataset_ref` with new `aoi_ids`. | The session block shows both. Add GOLD cases. |
| The display payload goes to the model. | Each tool builds its `CallToolResult`. A unit test checks that `content` has no payload. |
| The bearer token is forwarded to the MCP endpoint. | By default the call stays in the process. If you set `ZENO_MCP_URL`, set it only to this API. The token is never logged. |
| An MCP client without `X-Zeno-Profile` | The server uses the default profile. |
| Pulls stored before the migration have no `aoi_id_to_name`. | `load_statistics` falls back to the AOI names in the row. |

## Verification before merge

- Backend: `tests/unit`, `tests/api`, `tests/cli` only. Do not run
  `tests/tools` or `tests/agent` locally.
- Frontend: `pnpm exec vitest run`.
- GOLD full run against the latest baseline. Write the outputs to a durable
  folder, not to `/tmp`.
- Manual: run an analysis, then reload the thread. Open a thread from before
  the change. Pick an AOI in the UI, then ask for an analysis.

## Open questions

- Do MCP pulls and insights from external clients need a thread, so that they
  show in the app?
- Rate limits and quotas for external MCP calls.
- Do external MCP callers need the tile URLs from `pick_dataset`?
- Run the MCP server in the API process, or as its own service?
