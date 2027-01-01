"""The decider of zap mode: the texts it reads, and the shared client.

The decider is a decision model. It does not write text. It gets a situation
and a set of questions, each with a fixed list of options, and returns one
option for each question with a probability for each option.

The client is `src.shared.decisions`. `DECISION_PROVIDER` selects the
decider: "gemini" (Gemini Decision 1, the default) or "decider" (on
OpenRouter). Both take the same questions, so a benchmark can run zap on
each of them with no change to the code.
"""

from src.shared.decisions import Answer, DecisionError, Question, decide

__all__ = [
    "Answer",
    "CONTEXT",
    "DASHBOARD_CONTEXT",
    "DecisionError",
    "Question",
    "build_state",
    "decide",
]

# Tells the decider what the app is, so it reads indirect requests
# ("deforestation", "fires last year") as changes to the map.
CONTEXT = (
    "The user explores environmental data on a map with short, informal "
    "requests. The map shows one dataset and one area, and can chart the "
    "dataset for the area. Act on what the user means, not only on the "
    "words: a question about a topic asks for the dataset that measures it, "
    "and one request can change more than one thing."
)


# The same for a dashboard page. Zap adds content to the dashboard.
DASHBOARD_CONTEXT = (
    "The user edits a dashboard with short, informal requests. A dashboard "
    "is a page of charts, maps and notes about one area. Act on what the "
    "user means, not only on the words: a question about a topic asks for "
    "the dataset that measures it."
)


def build_state(
    prompt: str,
    current: dict[str, str],
    today: str,
    page: str = "map",
) -> str:
    """The text the decider reads: the app, today's date, the request and
    the current map or dashboard."""
    lines = "\n".join(
        f"- {label}: {value}" for label, value in current.items()
    )
    context = DASHBOARD_CONTEXT if page == "dashboard" else CONTEXT
    return (
        f"{context}\n\nToday is {today}.\n\nUser request: {prompt}\n\n"
        f"Current {page}:\n{lines}"
    )
