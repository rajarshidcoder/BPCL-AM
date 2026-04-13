import logging
from fastapi import APIRouter, Depends, HTTPException, status
from typing import List
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from datetime import datetime

from app.core.database import get_db
from app.core.config import settings
from app.modules.users.models import User
from . import schemas
from .service import asset_service
from ..auth.service import get_current_active_user
from app.core.enums import UserRole
from app.modules.webhooks.models import WebhookEvent
from app.modules.notifications.orchestrator import NotificationOrchestrator, normalize_mobile_for_sms

logger = logging.getLogger(__name__)
router = APIRouter()

# For foundational modules, we only require an active, authenticated user for all operations.
is_authenticated = get_current_active_user


def _build_asset_webhook_data(asset) -> dict:
    return {
        "id": asset.id,
        "asset_name": asset.asset_name,
        "asset_description": asset.asset_description,
        "lat": asset.lat,
        "long": asset.long,
        "city": asset.city,
        "state": asset.state,
        "pincode": asset.pincode,
        "is_active": bool(asset.is_active),
    }


async def _enqueue_asset_webhook_event(
    db: AsyncSession,
    *,
    action: str,
    asset,
    update_fields: dict | None = None,
):
    if not settings.ONM_WEBHOOK_URL or not settings.ONM_WEBHOOK_SECRET:
        return

    payload = _build_asset_webhook_data(asset)
    if action == "update" and update_fields is not None:
        payload = {"id": asset.id, **update_fields}
        if "asset_name" not in payload and asset.asset_name:
            payload["asset_name"] = asset.asset_name

    db.add(
        WebhookEvent(
            modulename="assets",
            action=action,
            payload=payload,
            status="pending",
            max_attempts=settings.ONM_WEBHOOK_MAX_ATTEMPTS,
        )
    )

@router.post("/", response_model=schemas.AssetOut, status_code=status.HTTP_201_CREATED)
async def create_asset(
    payload: schemas.AssetCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """[DEVELOPMENT] Creates a new master Asset. Requires ADMIN or BPCL_ENGINEER role."""
    if current_user.role not in [UserRole.ADMIN, UserRole.BPCL_ENGINEER]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Operation not permitted. Requires ADMIN or BPCL_ENGINEER role")
    try:
        existing = await asset_service.get_by_name(db, name=payload.asset_name)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Asset with name '{payload.asset_name}' already exists."
            )
        created_asset = await asset_service.create(
            db, obj_in=payload, actor_id=current_user.id, commit=False
        )
        await _enqueue_asset_webhook_event(db, action="create", asset=created_asset)
        await db.commit()
        await db.refresh(created_asset)
        return created_asset
    except HTTPException:
        raise
    except IntegrityError as e:
        await db.rollback()
        logger.error(f"IntegrityError creating asset: {e}")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An asset with these details might already exist due to a unique constraint.",
        )
    except Exception as e:
        await db.rollback()
        logger.error(f"Unexpected error in create_asset: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.get("/", response_model=List[schemas.AssetOut])
async def list_assets(
    db: AsyncSession = Depends(get_db),
    skip: int = 0, limit: int = 100,
    current_user: User = Depends(is_authenticated)
):
    """Retrieves a list of all master assets."""
    try:
        return await asset_service.get_multi(db, skip=skip, limit=limit)
    except Exception as e:
        logger.error(f"Unexpected error in list_assets: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.get("/{pk_id}", response_model=schemas.AssetWithProjects)
async def get_asset(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """Retrieves a single asset by its ID, including its associated projects."""
    try:
        db_obj = await asset_service.get_with_history(db, pk_id=pk_id)
        if not db_obj:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Asset not found")
        return db_obj
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_asset {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.put("/{pk_id}", response_model=schemas.AssetOut)
async def update_asset(
    pk_id: int,
    payload: schemas.AssetUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """[DEVELOPMENT] Updates an existing asset. Requires ADMIN or BPCL_ENGINEER role."""
    if current_user.role not in [UserRole.ADMIN, UserRole.BPCL_ENGINEER]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Operation not permitted. Requires ADMIN or BPCL_ENGINEER role")
    try:
        db_obj = await asset_service.get(db, pk_id=pk_id)
        if not db_obj:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Asset not found")
        
        updated_asset = await asset_service.update(
            db,
            db_obj=db_obj,
            obj_in=payload,
            actor_id=current_user.id,
        )
        await _enqueue_asset_webhook_event(
            db,
            action="update",
            asset=updated_asset,
            update_fields=payload.model_dump(exclude_unset=True),
        )
        await db.commit()
        await db.refresh(updated_asset)
        return updated_asset
    except HTTPException:
        raise
    except IntegrityError as e:
        await db.rollback()
        logger.error(f"IntegrityError updating asset {pk_id}: {e}")
        raise HTTPException(status.HTTP_409_CONFLICT, "Update failed due to a conflict with another record.")
    except Exception as e:
        await db.rollback()
        logger.error(f"Unexpected error in update_asset {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.delete("/{pk_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_asset(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """[DEVELOPMENT] Soft deletes an asset. Only ADMIN and BPCL_ENGINEER roles allowed."""
    # Only ADMIN and BPCL_ENGINEER may delete assets
    role_name = current_user.role.name if current_user.role else None
    if role_name not in (UserRole.ADMIN.value, UserRole.BPCL_ENGINEER.value):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Operation not permitted. Requires ADMIN or BPCL_ENGINEER role")
    
    try:
        deleted_obj = await asset_service.delete(db, pk_id=pk_id, actor_id=current_user.id)
        if not deleted_obj:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Asset with ID {pk_id} not found.")
        return None
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_asset {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.patch("/{pk_id}/weights", response_model=schemas.AssetOut)
async def update_asset_weights(
    pk_id: int,
    payload: schemas.AssetWeightUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """
    Updates the 'activity_weightage' configuration for an Asset.
    Validation: Ensures weights sum to 100%.
    Requires ADMIN or BPCL_ENGINEER role.
    """
    if current_user.role not in [UserRole.ADMIN, UserRole.BPCL_ENGINEER]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Operation not permitted. Requires ADMIN or BPCL_ENGINEER role")
    
    # Convert payload fields to weights dict
    weights = {
        'install_drs': payload.install_drs,
        'equipment': payload.equipment,
        'pneumatic_test': payload.pneumatic_test,
        'nitrogen_purging': payload.nitrogen_purging,
        'commissioning': payload.commissioning,
    }
    # Remove None values
    weights = {k: v for k, v in weights.items() if v is not None}
    
    # Update DB
    try:
        db_obj = await asset_service.get(db, pk_id=pk_id)
        if not db_obj:
            raise HTTPException(404, "Asset not found")
        
        # Capture old status to decide SUBMITTED vs RESUBMITTED notification
        old_status_id = db_obj.status_id
        is_resubmit = old_status_id == 6  # Status 6 = TM sent rework, EO is now resubmitting

        # Update the JSON column
        db_obj.activity_weightage = weights
        db_obj.updated_by = current_user.id
        db_obj.status_id = 14  # Mark as 'Updated' for review
        
        await db.commit()
        
        # Create a comment/remark if provided
        if payload.remarks and payload.remarks.strip():
            from app.modules.comments.schemas import CommentCreate
            from app.modules.comments.service import service as comment_service
            
            await comment_service.create(
                db,
                actor_id=current_user.id,
                obj_in=CommentCreate(
                    text=f"Weight Update: {payload.remarks}",
                    owner_type='weights',
                    owner_id=pk_id
                )
            )
            await db.commit()

        # --- Notifications: EO submitted or resubmitted, notify TM to review ---
        try:
            context = {
                "asset": db_obj.asset_name,
                "date": datetime.now().strftime("%d-%m-%Y")
            }

            actor_key = "WEIGHTAGE_RESUBMITTED_ACTOR" if is_resubmit else "WEIGHTAGE_SUBMITTED_ACTOR"
            receiver_key = "WEIGHTAGE_RESUBMITTED_RECEIVER" if is_resubmit else "WEIGHTAGE_SUBMITTED_RECEIVER"

            # Actor: self-confirmation for the EO
            await NotificationOrchestrator.notify(
                db,
                actor_key,
                [{"user_id": current_user.id, "role": UserRole.BPCL_ENGINEER.value,
                  "email": current_user.email, "name": current_user.full_name}],
                context
            )

            # Receiver: batch notify all TM users in a single call
            tm_users = (await db.execute(
                select(User).where(User.role == UserRole.TM, User.is_deleted == 0)
            )).scalars().all()

            if tm_users:
                tm_recipients = [
                    {"user_id": tm.id, "role": UserRole.TM.value,
                     "email": tm.email, "name": tm.full_name}
                    for tm in tm_users
                ]
                await NotificationOrchestrator.notify(db, receiver_key, tm_recipients, context)
        except Exception as notif_err:
            logger.error(f"Weightage notification failed for Asset {pk_id}: {notif_err}")

        # Load with comments using get_with_history
        db_obj = await asset_service.get_with_history(db, pk_id=pk_id)
        return db_obj
 
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating weights for Asset {pk_id}: {e}")
        await db.rollback()
        raise HTTPException(500, "Failed to update configuration.")