import logging
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List

from app.core.database import get_db

from app.modules.users.models import User
from . import schemas
from .service import service
from ..auth.service import get_current_active_user


logger = logging.getLogger(__name__)

router = APIRouter()

is_authenticated = get_current_active_user


@router.post("/", response_model=schemas.CommentOut, status_code=status.HTTP_201_CREATED)
async def create_comment(
        payload: schemas.CommentCreate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Creates a new comment on a specific resource."""
    try:
        # Log the attempt, including who is doing it and what they are commenting on.
        logger.info(
            f"User '{current_user.email}' creating comment on '{payload.owner_type}' (ID: {payload.owner_id})."
        )
        return await service.create(db, obj_in=payload, actor_id=current_user.id)
    except Exception as e:
        logger.error(f"Unexpected error in create_comment: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.get("/", response_model=List[schemas.CommentOut])
async def list_comments_for_owner(
        owner_type: str,
        owner_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Retrieves the comment history for a specific resource."""
    try:
        # Log the access request. This is useful for tracking who is viewing what.
        logger.debug(
            f"User '{current_user.email}' fetching comments for '{owner_type}' (ID: {owner_id})."
        )
        return await service.get_for_owner(db, owner_type=owner_type, owner_id=owner_id)
    except Exception as e:
        logger.error(f"Unexpected error in list_comments_for_owner: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.put("/{pk_id}", response_model=schemas.CommentOut)
async def update_comment(
        pk_id: int,
        payload: schemas.CommentUpdate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Updates a comment, with an ownership security check."""
    try:
        db_obj = await service.get(db, pk_id=pk_id)
        if not db_obj:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Comment not found")

        # This object-level security check is a critical piece of business logic.
        if db_obj.created_by != current_user.id and current_user.role.name != "ADMIN":
            # Log the failed authorization attempt for security auditing.
            logger.warning(
                f"SECURITY: User '{current_user.email}' failed to update comment ID {pk_id}. Not the owner."
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to edit this comment.")

        logger.info(f"User '{current_user.email}' updating comment ID {pk_id}.")
        return await service.update(db, db_obj=db_obj, obj_in=payload, actor_id=current_user.id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in update_comment {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.delete("/{pk_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Soft deletes a comment, with an ownership security check."""
    try:
        db_obj = await service.get(db, pk_id=pk_id)
        if not db_obj:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Comment not found")

        if db_obj.created_by != current_user.id:
            if current_user.role.name != "ADMIN":
                logger.warning(
                    f"SECURITY: User '{current_user.email}' failed to delete comment ID {pk_id}. Not the owner."
                )
                raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to delete this comment.")

        logger.info(f"User '{current_user.email}' deleting comment ID {pk_id}.")
        await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
        return None
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_comment {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )