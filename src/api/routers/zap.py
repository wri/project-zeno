"""Zap mode: one prompt to a plan for the map, with no agent."""

from fastapi import APIRouter, Depends, HTTPException

from src.api.auth.dependencies import require_admin
from src.api.schemas import UserModel
from src.api.services.zap.decider import DecisionError
from src.api.services.zap.models import ZapPlan, ZapRequest
from src.api.services.zap.planner import plan_zap
from src.shared.logging_config import get_logger

logger = get_logger(__name__)

router = APIRouter()


@router.post("/api/zap", response_model=ZapPlan)
async def zap(request: ZapRequest, user: UserModel = Depends(require_admin)):
    """
    Plan the changes for one prompt, with no agent. The decider (a decision
    model, see src/api/services/zap/decider.py) answers choice questions,
    and code turns the answers into steps.

    Experimental: admins and superusers only.

    On the map, the plan has up to three steps (show a dataset, go to an
    area, chart the dataset for the area). On a dashboard page
    (`current.page` is "dashboard", with `current.dashboard_id`), the plan
    has at most one step that adds to the dashboard or changes its layout.
    Zap removes nothing. Only the owner of the dashboard gets steps.

    The frontend runs the steps at once, keeps the state, and can undo each
    step (see docs/zap-mode-plan.md). This endpoint changes nothing on the
    server and stores nothing.
    """
    try:
        return await plan_zap(request.prompt, request.current, user.id)
    except DecisionError as exc:
        logger.error("zap_failed", error=str(exc))
        raise HTTPException(status_code=502, detail=str(exc))
