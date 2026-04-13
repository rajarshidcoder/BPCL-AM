import logging
from fastapi import APIRouter, Depends, HTTPException, status
from typing import List
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from app.core.database import get_db
from app.core.enums import MaterialConsumptionPermissions, UserRole
from app.modules.users.models import User
from . import schemas
from .service import material_consumption_service
from ..auth.service import get_current_active_user, require_permission

logger = logging.getLogger(__name__)
router = APIRouter()

# Permission dependencies
can_create = require_permission(MaterialConsumptionPermissions.CREATE)
can_update = require_permission(MaterialConsumptionPermissions.UPDATE)
can_delete = require_permission(MaterialConsumptionPermissions.DELETE)
can_approve = require_permission(MaterialConsumptionPermissions.APPROVE)
can_reject = require_permission(MaterialConsumptionPermissions.REJECT)
# For READ operations (LIST and VIEW DETAIL), use get_current_active_user for all authenticated users
is_authenticated = get_current_active_user


@router.post("", response_model=schemas.MaterialConsumptionOut, status_code=status.HTTP_201_CREATED)
async def create_material_consumption(
    payload: schemas.MaterialConsumptionCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_create)
):
    """Creates a new material consumption record. Requires CREATE permission."""
    try:
        return await material_consumption_service.create(db, obj_in=payload, actor_id=current_user.id)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Material consumption record with these details might already exist due to a unique constraint.",
        )
    except Exception as e:
        logger.error(f"Unexpected error in create_material_consumption: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.post("/bulk", response_model=schemas.MaterialConsumptionBulkResponse, status_code=status.HTTP_201_CREATED)
async def create_material_consumption_bulk(
    payload: schemas.MaterialConsumptionBulk,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_create)
):
    """
    Creates multiple material consumption records from a single submission.
    Each material in material_details becomes a separate database record.
    Requires CREATE permission.
    """
    try:
        records = await material_consumption_service.create_bulk(
            db, 
            obj_in=payload, 
            actor_id=current_user.id
        )
        await db.commit()
        return schemas.MaterialConsumptionBulkResponse(records=records, count=len(records))
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Failed to create material consumption records due to a constraint violation.",
        )
    except Exception as e:
        logger.error(f"Unexpected error in create_material_consumption_bulk: {str(e)}", exc_info=True)
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Error creating material consumption records: {str(e)}",
        )


@router.get("", response_model=List[schemas.MaterialConsumptionOut])
async def list_material_consumptions(
    bulk_upload: bool,
    db: AsyncSession = Depends(get_db),
    skip: int = 0, 
    limit: int = 100,
    current_user: User = Depends(is_authenticated)
):
    """Retrieves a list of all material consumption records. Open to all authenticated users."""
    # return await material_consumption_service.get_multi(
    #     db, 
    #     skip=skip, 
    #     limit=limit, 
    #     with_relations=True
    # )
    try:
        return await material_consumption_service.get_multi_by_bulk_flag(
        db,
        bulk_upload=bulk_upload,
        skip=skip,
        limit=limit,
        with_relations=True,
        current_user=current_user
        )
    except Exception as e:
        logger.error(f"Unexpected error in list_material_consumptions: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )



@router.get("/{pk_id}", response_model=schemas.MaterialConsumptionOut)
async def get_material_consumption(
    pk_id: int,
    # bulk_upload: bool,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """Retrieves a single material consumption record by its ID. Open to all authenticated users."""
    try:
        db_obj = await material_consumption_service.get(db, pk_id=pk_id, with_relations=True)
        # if db_obj.bulk_upload != bulk_upload:
        #     raise HTTPException(
        #         status_code=status.HTTP_404_NOT_FOUND,
        #         detail="Material consumption record not found"
        #     )
        if not db_obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail="Material consumption record not found"
            )
        return db_obj
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_material_consumption {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.put("/{pk_id}", response_model=schemas.MaterialConsumptionOut)
async def update_material_consumption(
    pk_id: int,
    payload: schemas.MaterialConsumptionUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_update)
):
    """
    Updates an existing material consumption record. 
    Requires UPDATE permission. 
    CONTRACTOR can only update their own records.
    """
    db_obj = await material_consumption_service.get(db, pk_id=pk_id)
    if not db_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="Material consumption record not found"
        )
    
    # CONTRACTOR can only update their own records
    if current_user.role == UserRole.CONTRACTOR and db_obj.created_by != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only update your own submissions"
        )
    
    try:
        updated_obj = await material_consumption_service.update(
            db, 
            db_obj=db_obj, 
            obj_in=payload, 
            actor_id=current_user.id
        )
        await db.commit()
        # Refresh with relations
        refreshed_obj = await material_consumption_service.get(
            db, 
            pk_id=pk_id, 
            with_relations=True
        )
        return refreshed_obj
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, 
            detail="Update failed due to a conflict with another record."
        )
    except Exception as e:
        logger.error(f"Unexpected error in update_material_consumption {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.delete("/{pk_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_material_consumption(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_delete)
):
    """Soft deletes a material consumption record. Requires DELETE permission."""
    try:
        deleted_obj = await material_consumption_service.delete(db, pk_id=pk_id, actor_id=current_user.id)
        if not deleted_obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail=f"Material consumption record with ID {pk_id} not found."
            )
        await db.commit()
        return None
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_material_consumption {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.patch("/{pk_id}/approve", response_model=schemas.MaterialConsumptionOut)
async def approve_material_consumption(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_approve)
):
    """
    Approves a material consumption record.
    Changes status to 'Approved'. Requires APPROVE permission.
    """
    db_obj = await material_consumption_service.get(db, pk_id=pk_id)
    if not db_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="Material consumption record not found"
        )
    
    # Update status to Approved (status_id=9)
    updated_obj = await material_consumption_service.update_status(
        db, 
        pk_id=pk_id, 
        status_id=9,  # Adjust based on your actual Approved status ID
        actor_id=current_user.id
    )
    await db.commit()
    
    # Refresh with relations
    refreshed_obj = await material_consumption_service.get(
        db, 
        pk_id=pk_id, 
        with_relations=True
    )
    return refreshed_obj


@router.patch("/{pk_id}/reject", response_model=schemas.MaterialConsumptionOut)
async def reject_material_consumption(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_reject)
):
    """
    Rejects a material consumption record.
    Changes status to 'Rejected'. Requires REJECT permission.
    """
    db_obj = await material_consumption_service.get(db, pk_id=pk_id)
    if not db_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="Material consumption record not found"
        )

    # Update status to Rejected (status_id=12)
    updated_obj = await material_consumption_service.update_status(
        db, 
        pk_id=pk_id, 
        status_id=12,  # Adjust based on your actual Rejected status ID
        actor_id=current_user.id
    )
    await db.commit()
    
    # Refresh with relations
    refreshed_obj = await material_consumption_service.get(
        db, 
        pk_id=pk_id, 
        with_relations=True
    )
    return refreshed_obj


@router.patch("/{pk_id}/approve_or_reject", response_model=schemas.MaterialConsumptionOut)
async def approve_or_reject_material_consumption(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_approve or can_reject),
    approve: bool = True
):
    """
    Approves or rejects a material consumption record.
    Changes status to 'Approved' or 'Rejected'. Requires APPROVE or REJECT permission.
    """
    db_obj = await material_consumption_service.get(db, pk_id=pk_id)
    if not db_obj:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, 
            detail="Material consumption record not found"
        )

    # Update status to Rejected (status_id=12)
    updated_obj = await material_consumption_service.update_status(
        db, 
        pk_id=pk_id, 
        status_id= 9 if approve else 12,  # Adjust based on your actual Approved (9) /Rejected (12) status IDs
        actor_id=current_user.id
    )
    await db.commit()
    
    # Refresh with relations
    refreshed_obj = await material_consumption_service.get(
        db, 
        pk_id=pk_id, 
        with_relations=True
    )
    return refreshed_obj

@router.patch("/approve_or_reject", response_model=List[schemas.MaterialConsumptionOut])
async def approve_or_reject_material_consumption_bulk(
    payload: schemas.MaterialConsumptionBulkApproveReject,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_approve or can_reject)
):
    status_id = 9 if payload.approve else 12

    records = await material_consumption_service.update_status_bulk(
        db,
        pk_ids=payload.ids,
        status_id=status_id,
        actor_id=current_user.id,
        remarks=payload.remarks
    )

    await db.commit()
    return records