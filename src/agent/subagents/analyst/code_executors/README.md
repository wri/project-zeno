# Code executors

The code executors for `generate_insights`. A model writes Python, the executor runs it on the pulled data, and the code saves `chart_data.csv` and `insight.json`.

## Overview

- **`CodeExecutor`** (`base.py`): the interface. `build_file_references(dataframes)` gives the prompt section that names the inputs. `execute(prompt, dataframes)` runs the analysis and returns an `ExecutionResult`. Errors are returned in `error`, not raised.
- **`make_code_executor()`** (`factory.py`): the executor to use. Callers use this function, not a class. Only the Gemini executor exists now; see `docs/external-code-sandbox-plan.md` for the sandbox executor.
- **`GeminiCodeExecutor`**: runs the code with Gemini's native code execution. It sends each DataFrame as CSV inline data.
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
    error: Optional[str] = None       # set when every model failed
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
