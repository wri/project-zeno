"""Who calls a tool, read from the HTTP request of the MCP call.

- ``Authorization: Bearer <token>``: the user, resolved the same way as for
  the REST API (a Resource Watch token or a machine key). The tools write
  pulls and insights as this user, and read only this user's pulls.
- ``X-Zeno-Thread-Id``: the chat thread the call belongs to, stored with
  the pulls and the insights. None for a call from outside a thread.
- ``X-Zeno-Language``: the language of the user-facing text.
"""

from dataclasses import dataclass
from typing import Optional

import structlog
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Request

from src.agent.language import DEFAULT_LANGUAGE
from src.api.auth.dependencies import (
    _get_or_create_user,
    fetch_user_from_rw_api,
)
from src.shared.database import get_session_from_pool
from src.shared.request_context import set_current_user_id

THREAD_HEADER = "x-zeno-thread-id"
LANGUAGE_HEADER = "x-zeno-language"


class Unauthenticated(PermissionError):
    pass


@dataclass(frozen=True)
class Caller:
    user_id: str
    thread_id: Optional[str]
    language: str


def _request_of(ctx) -> Optional[Request]:
    try:
        request = ctx.request_context.request
    except (AttributeError, ValueError):
        return None
    return request if isinstance(request, Request) else None


async def bind_caller(ctx) -> Caller:
    """Resolve the caller of this MCP request and bind it to the context
    that the tool cores read (``current_user_id``, the structlog
    ``thread_id``)."""
    request = _request_of(ctx)
    if request is None:
        raise Unauthenticated("This tool needs an HTTP request with a user.")
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise Unauthenticated("Missing Bearer token in Authorization header.")

    async with get_session_from_pool() as session:
        user_info = await fetch_user_from_rw_api(
            request,
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=token),
            session,
        )
        if user_info is None:
            raise Unauthenticated("The token names no user.")
        user = await _get_or_create_user(user_info, session)

    thread_id = request.headers.get(THREAD_HEADER) or None
    language = request.headers.get(LANGUAGE_HEADER) or DEFAULT_LANGUAGE
    set_current_user_id(user.id)
    structlog.contextvars.bind_contextvars(
        user_id=user.id, thread_id=thread_id
    )
    return Caller(user_id=user.id, thread_id=thread_id, language=language)
