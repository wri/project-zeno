# Code executors

The code executors for `generate_insights`. A model writes Python, the executor runs it on the pulled data, and the code saves `chart_data.csv` and `insight.json`.

## Overview

- **`CodeExecutor`** (`base.py`): the interface. `build_file_references(inputs)` gives the prompt section that names the inputs. `execute(prompt, inputs)` runs the analysis and returns an `ExecutionResult`. Errors are returned in `error`, not raised. `loads_pulls` tells the caller what inputs to give, and `load_rule` is the workflow line that tells the model how to load them.
- **`make_code_executor()`** (`factory.py`): the executor that `CODE_EXECUTOR` selects. Callers use this function, not a class.
- **`GeminiCodeExecutor`** (`CODE_EXECUTOR=gemini`, default): runs the code with Gemini's native code execution. It sends each DataFrame as CSV inline data.
- **`SandboxCodeExecutor`** (`CODE_EXECUTOR=sandbox`): a model from `MODEL_REGISTRY` writes the code, and an E2B sandbox runs it. See "How the sandbox executor works" below.
- **`ExecutionResult`**: the result dataclass.

## Usage

```python
from src.agent.subagents.analyst.code_executors import make_code_executor
import pandas as pd

dataframes = [
    (df1, "Odisha tree cover loss"),
    (df2, "Assam tree cover loss"),
]

executor = make_code_executor()
prompt = build_analysis_prompt(query, executor.build_file_references(dataframes), ...)
result = await executor.execute(prompt, dataframes)

if result.error is None:
    print(result.chart_data)  # rows of chart_data.csv
    print(result.insight)     # MultiChartInsight from insight.json
```

## How the Gemini executor works

1. **DataFrames → inline_data**: Convert DataFrames directly to CSV bytes
2. **Send to Gemini**: Pass as inline_data in request (no file upload)
3. **Code execution**: Gemini runs Python code in sandbox
4. **Parse response**: Extract text, code, and chart_data.csv

**Benefits:**
- No file I/O or temp directories
- No upload/delete lifecycle
- Stateless and simple
- Fast execution

## How the sandbox executor works

Files: `sandbox_executor.py` (the model loop), `sandbox.py` (the session interface and `E2BSession`), `src/agent/datasets/pull_table.py` (the table steps).

1. **Inputs.** The caller gives a `PullRef` for each pull with a source URL, and a DataFrame for each pull with inline data (old threads). The agent does not fetch the pulls.
2. **Session.** One E2B session for each analysis. The network allows only the hosts of the pulls. For the analytics API host, the E2B proxy adds the `Authorization` and `X-environment` headers to each https request. The code in the sandbox cannot read them.
3. **Setup cell.** It runs the source of `pull_table.py` and defines `load_pull(pull_id)`. `load_pull` fetches the pull and makes the same table as `prepare_dataframes`. DataFrames are written as `input_file_{i}.csv`.
4. **Model loop.** `CODING_MODEL` (a `MODEL_REGISTRY` name, with `CODING_FALLBACK_MODELS` as fallbacks) has one tool, `run_python`. Each call runs one cell. The output goes back to the model, cut to 4,000 characters.
5. **Limits.** At most `SANDBOX_MAX_TOOL_CALLS` cells and that number plus 3 model calls, `SANDBOX_CELL_TIMEOUT_S` for each cell, `SANDBOX_SESSION_TIMEOUT_S` for the session.
6. **Outputs.** When the model stops, the executor reads `chart_data.csv` and `insight.json`. If one is missing or not valid, the model gets one more turn to fix it.
7. **Code that users see.** `load_pull("<id>")` becomes `pd.read_csv("input_file_{i}.csv")`. Then the caller changes it to a fetch from the source URL, as for the Gemini executor.

Tests use a local session that runs the cells with `exec()` (`tests/unit/agent/test_sandbox_executor.py`). It is not a security boundary.

## Implementation Details

### Inline Data Format

```python
inline_part = {
    "inline_data": {
        "mime_type": "text/csv",
        "data": df.to_csv(index=False).encode("utf-8")
    }
}
```

### Response Parsing

Gemini returns:
- `part.text`: Analysis text
- `part.executable_code`: Python code executed
- `part.code_execution_result`: Execution output
- `part.inline_data`: `chart_data.csv` (`text/csv`) and `insight.json` (`application/json`)

### ExecutionResult

```python
@dataclass
class ExecutionResult:
    parts: List[CodeActPart]          # text, code blocks and execution outputs, in order
    chart_data: Optional[List[Dict]]  # rows of chart_data.csv
    insight: Optional[MultiChartInsight]  # parsed insight.json
    error: Optional[str] = None       # set when the analysis could not run
```

**Note**: When the `generate_insights` tool stores `parts` in the agent state, it base64-encodes each part's `content` (`_encode_parts` in `tool.py`) to avoid JSON parsing issues on the frontend. Consumers of the agent state decode the content with `base64.b64decode()`.

## Best Practices

1. **Handle errors**: Check `result.error` field before using results
2. **Validate chart_data**: Ensure it's not None before using
3. **Keep DataFrames clean**: Drop constant columns before passing
4. **Reuse executor**: Create once and reuse for multiple analyses if needed

## Troubleshooting

- **No chart_data**: Check if Gemini code saved `chart_data.csv`
- **API errors**: Check Gemini API key and quota
- **Large DataFrames**: Consider sampling or chunking data
- **Parse errors**: Ensure DataFrames have valid column names
