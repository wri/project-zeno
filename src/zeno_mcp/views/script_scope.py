"""The names the view scripts share.

A view is one script: ``SHARED_SCRIPTS`` and the view's own script, joined
(``render_view``). So a file uses names that another file defines, and a
linter that reads one file at a time reports them as undefined or unused.
Each file declares them in the ESLint directive comments ``/* global ... */``
(the names it uses from the other files) and ``/* exported ... */`` (its
names that the other files use). ``expected_directives`` computes both from
the code, and a unit test checks that each file has them.
"""

import re

from src.zeno_mcp.views import SHARED_SCRIPTS, VIEW_DIR, VIEWS

_TOP_LEVEL = re.compile(
    r"^(?:async\s+)?(?:function\s+|const\s+|let\s+)([A-Za-z_$][\w$]*)", re.M
)
_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
_STRING = re.compile(r'"(?:\\.|[^"\\\n])*"|' r"'(?:\\.|[^'\\\n])*'")


def script_files() -> list[str]:
    return [*SHARED_SCRIPTS, *(script for _, script in VIEWS.values())]


def _owners(filename: str) -> list[str]:
    """The files whose names ``filename`` can use: the shared scripts. A
    view's script is never on a page with another view's script."""
    return [f for f in SHARED_SCRIPTS if f != filename]


def _code(filename: str) -> str:
    """The file without comments and plain string literals (template
    literals stay: their ``${...}`` parts are code)."""
    text = (VIEW_DIR / filename).read_text(encoding="utf-8")
    return _STRING.sub('""', _COMMENT.sub(" ", text))


def defined_names(filename: str) -> set[str]:
    return set(_TOP_LEVEL.findall(_code(filename)))


def _uses(code: str, name: str) -> bool:
    # A use, not a property (``x.name``) or an object key (``name:``).
    pattern = rf"(?<![\w$.]){re.escape(name)}(?![\w$])(?!\s*:(?!:))"
    return re.search(pattern, code) is not None


def expected_directives() -> dict[str, tuple[list[str], list[str]]]:
    """File → (its ``global`` names, its ``exported`` names), sorted."""
    files = script_files()
    defined = {f: defined_names(f) for f in files}
    used_from: dict[str, set[str]] = {f: set() for f in files}
    exported: dict[str, set[str]] = {f: set() for f in files}
    for user in files:
        code = _code(user)
        for owner in _owners(user):
            for name in defined[owner] - defined[user]:
                if _uses(code, name):
                    used_from[user].add(name)
                    exported[owner].add(name)
    return {f: (sorted(used_from[f]), sorted(exported[f])) for f in files}


def directives_in(filename: str) -> tuple[list[str], list[str]]:
    """The names of the file's ``global`` and ``exported`` comments."""
    text = (VIEW_DIR / filename).read_text(encoding="utf-8")

    def names(kind: str) -> list[str]:
        match = re.search(rf"/\* {kind} (.*?) \*/", text, re.S)
        return (
            sorted(match.group(1).replace(",", " ").split()) if match else []
        )

    return names("global"), names("exported")
