import logging
from typing import Literal, Dict, Any, Union, List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from pydantic import BaseModel

from app.core.database import get_db
from app.modules.auth.service import get_current_active_user
from .schemas import ActivityDashboardOut
from .workflow_service import workflow_service
from app.modules.users.models import User

logger = logging.getLogger(__name__)
router = APIRouter()


# class ReviewRequest(BaseModel):
#     """Payload for submitting a TPI or BPCL Engineer review."""
#     owner_type: Literal["install_drs", "equipment", "pneumatic_test", "nitrogen_purging", "commissioning","material_consumptions", "weights","project", "site"]
#     owner_id: list[int]
#     action: Literal["APPROVE", "REWORK","REJECT"]
#     remarks: str



class ReviewRequest(BaseModel):
    """Payload for submitting a TPI or BPCL Engineer review."""
    owner_type: Literal["project","site","install_drs", "equipment", "pneumatic_test", "nitrogen_purging", "commissioning","material_consumptions","activity_log","weights"]
    owner_id: Union[int, List[int]]
    action: Literal["APPROVE", "REWORK","REJECT"]
    remarks: str

@router.post("/", status_code=status.HTTP_200_OK)
async def submit_activity_review(
        payload: ReviewRequest,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(get_current_active_user)
):
    """
    Handles all TPI/BPCL approvals and rework requests.
    This endpoint manages the status transitions and recalculates project progress.
    """
    try:
        updated_record = await workflow_service.handle_review(
            db,
            owner_type=payload.owner_type,
            owner_id=payload.owner_id,
            action=payload.action.upper(),
            remarks=payload.remarks,
            user=current_user
        )
        return updated_record
    except HTTPException as e:
        # Re-raise validation errors with their specific status codes
        raise e
    except Exception as e:
        logger.exception(f"FATAL: Review failed for {payload.owner_type} ID {payload.owner_id}")
        raise HTTPException(status_code=500, detail="An internal server error occurred during the review process.")


@router.get("/dashboard/{site_id}", response_model=ActivityDashboardOut)
async def get_activity_dashboard(
        site_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(get_current_active_user)
):
    """
    Retrieves the activity dashboard status for a specific site.
    Shows the status and progress of all activities for the site.
    """
    try:
        dashboard_data = await workflow_service.get_dashboard_status(db, site_id=site_id)

        if not dashboard_data:
            raise HTTPException(status_code=404, detail="Site or Project not found.")

        return dashboard_data
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_activity_dashboard for site {site_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )
