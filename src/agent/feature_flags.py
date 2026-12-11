"""Parse the ``ff`` feature flag value of a chat request.

``ff`` is a comma-separated list of tokens, the same format as the
frontend's ``?ff=`` URL parameter. A token is one of:

- a profile name (see ``src/agent/agent_config.py``), such as
  ``experimental``. At most one profile token.
- ``model-<name>``, where ``<name>`` is a key of ``MODEL_REGISTRY``
  (``src/agent/llms.py``), such as ``model-sonnet``. It replaces ``MODEL``
  as the model that drives the agent for this request. At most one model
  token. Only admin, superuser and machine users can send it (see
  ``src/api/routers/chat.py``).

Examples: ``experimental``, ``model-sonnet``, ``lgms,model-gemini-flash``.
"""

from dataclasses import dataclass
from typing import Optional

from src.agent.llms import AVAILABLE_MODELS, MODEL_REGISTRY

MODEL_FLAG_PREFIX = "model-"


class FeatureFlagError(ValueError):
    """The ``ff`` value is not valid."""


@dataclass(frozen=True)
class FeatureFlags:
    """The parts of an ``ff`` value."""

    profile: Optional[str] = None
    model: Optional[str] = None


def parse_ff(ff: Optional[str]) -> FeatureFlags:
    """Split ``ff`` into a profile name and a model name.

    Raises ``FeatureFlagError`` when ``ff`` has more than one profile token,
    more than one model token, or a model token for a model that is not in
    ``MODEL_REGISTRY``. An unknown profile name is not an error here: the
    registry falls back to the default profile for it.
    """
    profile: Optional[str] = None
    model: Optional[str] = None
    for raw in (ff or "").split(","):
        token = raw.strip()
        if not token:
            continue
        if token.startswith(MODEL_FLAG_PREFIX):
            name = token.removeprefix(MODEL_FLAG_PREFIX)
            if model is not None:
                raise FeatureFlagError(
                    f"ff names more than one model: {model!r}, {name!r}"
                )
            if name not in MODEL_REGISTRY:
                raise FeatureFlagError(
                    f"Unknown model {name!r} in ff. "
                    f"Available models: {AVAILABLE_MODELS}"
                )
            model = name
        else:
            if profile is not None:
                raise FeatureFlagError(
                    f"ff names more than one profile: {profile!r}, {token!r}"
                )
            profile = token
    return FeatureFlags(profile=profile, model=model)
