import logging
from fastapi import APIRouter, Depends, HTTPException, status
from typing import List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.core.database import get_db
from app.modules.users.models import User
from . import schemas
from .service import status_service
from ..auth.service import get_current_active_user

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("", response_model=schemas.StatusOut, status_code=status.HTTP_201_CREATED)
async def create_status(
    payload: schemas.StatusCreate,
    db: AsyncSession = Depends(get_db),
):
    """Creates a new master status record for system setup."""
    try:
        status_obj = await status_service.create(db, obj_in=payload, actor_id=None)
        return status_obj
    except IntegrityError as e:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Status with name '{payload.status_name}' already exists.",
        )
    except Exception as e:
        logger.error(f"Unexpected error in create_status: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )
@router.get("", response_model=List[schemas.StatusOut])
async def list_statuses(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    skip: int = 0,
    limit: int = 100,
):
    """Retrieves all active status records."""
    try:
        return await status_service.get_multi(db, skip=skip, limit=limit, with_relations=True)
    except Exception as e:
        logger.error(f"Unexpected error in list_statuses: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.get("/{pk_id}", response_model=schemas.StatusOut)
async def get_status(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Retrieves a single status record by ID."""
    try:
        db_obj = await status_service.get(db, pk_id=pk_id, with_relations=True)
        if not db_obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Status not found",
            )
        return db_obj
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_status {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )
