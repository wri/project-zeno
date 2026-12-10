"""Views: the HTML that an MCP Apps host draws for a tool's result.

Ported from the MCP server of wri/project-zeno#873 (``src/mcp/views``). The
CSS and the scripts are the same files. This module serves them with the
``mcp`` SDK in place of ``fastmcp``.

A host that supports the MCP Apps extension (``io.modelcontextprotocol/ui``)
reads the ``ui://`` resource a tool names in ``_meta.ui.resourceUri`` and
shows it in a sandboxed iframe next to the tool call. The view gets the
tool's arguments and result over postMessage. A host without the extension
ignores the metadata and shows the tool's text.

The view reads ``structuredContent.view`` (``src/zeno_mcp/views/payloads.py``):
the result in the shape the view draws. The agent drops that key before it
stores the artifact (``src/agent/tools/chain_mcp.py``), so the rows of a pull
do not go into the checkpoint.

Each view is one self-contained HTML document: the shared CSS and scripts
and the WRI and Land & Carbon Lab logos of its footer are inlined. It needs
no network except the IBM Plex fonts, which its CSP allows.
"""

from functools import cache
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.resources import TextResource

VIEW_DIR = Path(__file__).parent

UI_MIME_TYPE = "text/html;profile=mcp-app"

SHARED_SCRIPTS = ("bridge.js", "components.js", "charts.js", "reproduce.js")

# The partners of the footer, as inline SVG.
LOGOS = ("logos/wri.svg", "logos/lcl.svg")

# View name → (title, script).
VIEWS = {
    "areas": ("GNW areas", "areas.js"),
    "datasets": ("GNW datasets", "datasets.js"),
    "data": ("GNW data", "data.js"),
    "charts": ("GNW charts", "charts-view.js"),
}

# Tool name → the view that draws its result.
TOOL_VIEWS = {
    "pick_aoi": "areas",
    "pick_dataset": "datasets",
    "pull_data": "data",
    "generate_insights": "charts",
}

# The `_meta.ui` of every view resource, in the MCP Apps wire format.
VIEW_RESOURCE_UI = {
    "csp": {
        "resourceDomains": [
            "https://fonts.googleapis.com",
            "https://fonts.gstatic.com",
        ]
    },
    # The Reproduce panel's Copy buttons write to the clipboard.
    "permissions": {"clipboardWrite": {}},
    "prefersBorder": False,
}

_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
{css}
</style>
</head>
<body>
<main id="app"></main>
<footer class="brand">
<span>Global Nature Watch</span>
<span class="logos">
{logos}
</span>
</footer>
<script>
{script}
</script>
</body>
</html>
"""


def view_uri(name: str) -> str:
    return f"ui://gnw/{name}.html"


def _read(filename: str) -> str:
    return (VIEW_DIR / filename).read_text(encoding="utf-8")


@cache
def render_view(name: str) -> str:
    """The HTML document of a view, with its CSS and scripts inlined."""
    title, script = VIEWS[name]
    scripts = [_read(filename) for filename in (*SHARED_SCRIPTS, script)]
    return _PAGE.format(
        title=title,
        css=_read("base.css"),
        logos="\n".join(_read(filename).strip() for filename in LOGOS),
        script="\n".join(scripts),
    )


def tool_meta(tool_name: str) -> Optional[dict]:
    """The `_meta` that points a tool at its view."""
    view = TOOL_VIEWS.get(tool_name)
    return {"ui": {"resourceUri": view_uri(view)}} if view else None


def register_views(server: FastMCP) -> None:
    """Serve every view as a `ui://gnw/<name>.html` resource."""
    for name, (title, _) in VIEWS.items():
        server.add_resource(
            TextResource(
                uri=view_uri(name),
                name=f"{name}_view",
                title=title,
                description=f"The MCP Apps view of the {name} tool.",
                text=render_view(name),
                mime_type=UI_MIME_TYPE,
                meta={"ui": VIEW_RESOURCE_UI},
            )
        )
