from __future__ import annotations

import logging
from datetime import date
from typing import List, Optional, Union, Literal

from fastapi import APIRouter, Depends, HTTPException, status as http_status, Query
from sqlalchemy import select, func, asc, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.pagination import create_paginated_response
from app.core.enums import ActivityPermissions, SubEquipmentType, UserRole
from app.modules.common.base_schemas import (
    PaginatedResponse,
    Filters,
    StatusFilterOption,
    StatusFilterCategory,
    AssetTypeFilterCategory,
    UserFilterCategory,
    ActivityTypeFilterCategory,
    ActivityTypeFilterOption,
)
from app.modules.common.base_service import SortOrder, get_available_statuses_with_counts
from app.modules.common.search import apply_search_filter
from app.modules.users.models import User
from app.modules.comments.service import service as comment_service
from app.modules.auth.service import require_permission, get_current_active_user

from . import schemas
from .services import service
from .models import Equipment
logger = logging.getLogger(__name__)
router = APIRouter()

# ---------------------------------------------------------------------------
# Permission Dependencies for this Module
# ---------------------------------------------------------------------------
is_authenticated = get_current_active_user
can_create_equipment = require_permission(ActivityPermissions.SUBMIT_CREATE_EQUIPMENT)

# ---------------------------------------------------------------------------
# Search configuration (Open/Closed Principle)
# ---------------------------------------------------------------------------
# Extend this list to make additional columns searchable.
# apply_search_filter (imported from common) never needs to change.
# ---------------------------------------------------------------------------
EQUIPMENT_SEARCH_FIELDS: list[str] = [
    "equipment_number",
]


# ============================================================================
# 0. CREATE EQUIPMENT (NEW - SiteActivity-based JSON storage)
# ============================================================================
@router.post(
    "/activity",
    response_model=schemas.EquipmentActivityOut,
    status_code=http_status.HTTP_201_CREATED,
)
async def create_equipment_activity(
    payload: schemas.EquipmentActivityCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated),
):
    """
    Create a new equipment record stored as SiteActivity with JSON structure.

    **Data Storage:**
    - Equipment details stored in `activity_details` JSONB column
    - Sub-equipment data (meter, gauge, regulator, filter, gds) stored hierarchically
    - File blob keys stored in `activity_attachments` JSONB column

    **Document Handling (Media/Files):**
    - DRS capacity is auto-populated from `project.demand_scm` (non-editable)
    - File uploads must be done BEFORE creating equipment:
      1. Use POST /api/documents/upload to upload files and get blob keys
      2. Organize blob keys by equipment component:
         ```json
         {
           "meter_001": ["path/to/meter_image.jpg"],
           "gds_001": ["path/to/gds_cert.pdf"],
           "filter_001": ["path/to/filter_image.png"],
           "regulator_001": ["path/to/regulator_spec.pdf"]
         }
         ```
      3. Pass this structure as `activity_attachments` in request payload
    - Response includes `activity_attachment_urls` with generated download URLs:
      ```json
      {
        "meter_001": ["/api/documents/download/123"],
        "gds_001": ["/api/documents/download/124"]
      }
      ```

    **Permission:** Only SUPERVISOR role users can create equipment.

    **Returns:** Equipment activity with generated equipment_number and SiteActivity ID.
    """
    # Authorization: Only supervisors can create equipment
    if current_user.role != UserRole.SUPERVISOR:
        logger.warning(
            f"Unauthorized equipment creation attempt by user {current_user.id} "
            f"with role {current_user.role}"
        )
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail={
                "error": "unauthorized",
                "message": "Only supervisors can create equipment",
                "user_id": current_user.id,
                "required_role": "SUPERVISOR",
                "user_role": str(current_user.role),
            },
        )

    try:
        logger.info(
            f"Creating equipment activity for site {payload.site_id} "
            f"by supervisor {current_user.id}"
        )
        equipment_activity = await service.create_equipment_activity(
            db, obj_in=payload, actor_id=current_user.id
        )
        logger.info(
            f"Successfully created equipment: {equipment_activity.equipment_number}"
        )
        return equipment_activity
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating equipment activity: {str(e)}", exc_info=True)
        raise HTTPException(500, "Failed to create equipment activity")


# ============================================================================
# GET EQUIPMENT ACTIVITY BY ID
# ============================================================================
@router.get(
    "/activity/{site_activity_id}",
    response_model=schemas.EquipmentActivityOut,
)
async def get_equipment_activity(
    site_activity_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated),
):
    """
    Retrieve an equipment activity record by SiteActivity ID.
    
    Returns the complete equipment details from activity_details JSONB field.
    
    **Permission:** Only authenticated users with access to the site can view.
    """
    try:
        logger.info(
            f"Retrieving equipment activity {site_activity_id} for user {current_user.id}"
        )
        equipment_activity = await service.get_equipment_activity(
            db, site_activity_id=site_activity_id, actor_id=current_user.id
        )
        logger.info(f"Successfully retrieved equipment activity {site_activity_id}")
        return equipment_activity
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving equipment activity: {str(e)}", exc_info=True)
        raise HTTPException(500, "Failed to retrieve equipment activity")

@router.get(
    "/activity/site/{site_id}",
    response_model=PaginatedResponse[schemas.EquipmentActivityOut],
)
async def list_equipment_activities_by_site(
    site_id: int,
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    per_page: int = Query(10, ge=1, le=1000, description="Items per page"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated),
):
    """List equipment activities for a site with pagination."""
    try:
        items, total_count = await service.list_equipment_activities_by_site(
            db,
            site_id=site_id,
            actor_id=current_user.id,
            page=page,
            per_page=per_page,
        )
        return create_paginated_response(items, total_count, page, per_page)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Error listing equipment activities for site {site_id}: {str(e)}",
            exc_info=True,
        )
        raise HTTPException(500, "Failed to list equipment activities")


@router.patch(
    "/activity/{site_activity_id}",
    response_model=schemas.EquipmentActivityOut,
)
async def update_equipment_activity(
    site_activity_id: int,
    payload: schemas.EquipmentActivityUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated),
):
    """Partially update an existing equipment activity record."""
    if current_user.role != UserRole.SUPERVISOR:
        logger.warning(
            f"Unauthorized equipment activity update attempt by user {current_user.id} "
            f"with role {current_user.role}"
        )
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail={
                "error": "unauthorized",
                "message": "Only supervisors can update equipment",
                "user_id": current_user.id,
                "required_role": "SUPERVISOR",
                "user_role": str(current_user.role),
            },
        )

    try:
        return await service.update_equipment_activity(
            db,
            site_activity_id=site_activity_id,
            obj_in=payload,
            actor_id=current_user.id,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating equipment activity: {str(e)}", exc_info=True)
        raise HTTPException(500, "Failed to update equipment activity")


@router.delete(
    "/activity/{site_activity_id}",
    status_code=http_status.HTTP_200_OK,
)
async def delete_equipment_activity(
    site_activity_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated),
):
    """Soft delete an equipment activity record."""
    if current_user.role != UserRole.SUPERVISOR:
        logger.warning(
            f"Unauthorized equipment activity delete attempt by user {current_user.id} "
            f"with role {current_user.role}"
        )
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail={
                "error": "unauthorized",
                "message": "Only supervisors can delete equipment",
                "user_id": current_user.id,
                "required_role": "SUPERVISOR",
                "user_role": str(current_user.role),
            },
        )

    try:
        await service.delete_equipment_activity(
            db,
            site_activity_id=site_activity_id,
            actor_id=current_user.id,
        )
        return {"message": "Equipment activity deleted successfully."}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting equipment activity: {str(e)}", exc_info=True)
        raise HTTPException(500, "Failed to delete equipment activity")


@router.delete(
    "/activity/{site_activity_id}/sub-equipment",
    response_model=schemas.EquipmentActivityOut,
)
async def delete_equipment_activity_sub_equipment(
    site_activity_id: int,
    sub_equipment_ids: List[int] = Query(
        ...,
        description="List of backend-generated sub-equipment IDs to delete",
    ),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated),
):
    """Delete one or more nested sub-equipment entries by ID and return updated activity."""
    if current_user.role != UserRole.SUPERVISOR:
        logger.warning(
            f"Unauthorized activity sub-equipment delete attempt by user {current_user.id} "
            f"with role {current_user.role}"
        )
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail={
                "error": "unauthorized",
                "message": "Only supervisors can delete sub-equipment",
                "user_id": current_user.id,
                "required_role": "SUPERVISOR",
                "user_role": str(current_user.role),
            },
        )

    try:
        return await service.delete_activity_sub_equipment(
            db,
            site_activity_id=site_activity_id,
            sub_equipment_ids=sub_equipment_ids,
            actor_id=current_user.id,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Error deleting activity sub-equipment for activity {site_activity_id}: {str(e)}",
            exc_info=True,
        )
        raise HTTPException(500, "Failed to delete activity sub-equipment")


# # ============================================================================
# # 1. LIST EQUIPMENT & FILTER BY DATE
# # ============================================================================
# @router.get("", response_model=PaginatedResponse[schemas.EquipmentOut])
# async def list_equipment(
#     activity_date: Optional[date] = Query(
#         None, description="Filter by activity date"
#     ),
#     site_id: List[int] = Query(None, description="Filter by site ID(s) - supports multiple values"),
#     status_id: List[int] = Query(
#         None, description="Filter by status ID(s) - supports multiple values"
#     ),
#     is_meter_available: Optional[bool] = Query(
#         None, description="Filter by meter availability"
#     ),
#     start_date: Optional[date] = Query(
#         None, description="Filter by start date (activity_date >=)"
#     ),
#     end_date: Optional[date] = Query(
#         None, description="Filter by end date (activity_date <=)"
#     ),
#     search: Optional[str] = Query(None, description="Search by equipment number"),
#     sort_by: Optional[str] = Query(
#         "activity_date", description="Field to sort by (id, activity_date, created_date, updated_date)"
#     ),
#     order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
#     page: int = Query(1, ge=1, description="Page number (1-indexed)"),
#     per_page: int = Query(10, ge=1, le=1000, description="Items per page"),
#     db: AsyncSession = Depends(get_db),
#     current_user: User = Depends(is_authenticated),
# ):
#     """
#     Retrieves a paginated list of equipment records with comprehensive filtering, sorting, and search.

#     Query Parameters:
#         - activity_date: Filter by activity date
#         - site_id: Filter by site ID
#         - status_id: Filter by status ID
#         - is_meter_available: Filter by meter availability (true/false)
#         - start_date: Filter by start date (activity_date >=)
#         - end_date: Filter by end date (activity_date <=)
#         - search: Search by equipment number
#         - sort_by: Field to sort by (default: activity_date)
#         - order: Sort order - asc or desc (default: desc)
#         - page: Page number (1-indexed)
#         - per_page: Items per page (max 1000)

#     Returns:
#         - items: List of equipment records for the current page
#         - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
#     """
#     # Build base query WITHOUT status_id filter (for available_statuses — ignore-self)
#     base_query = select(Equipment).where(Equipment.is_deleted == 0)

#     # Draft visibility: only the creator can see their own drafts (status_id=3)
#     base_query = base_query.where(
#         (Equipment.status_id != 3) | (Equipment.created_by == current_user.id)
#     )
#     if site_id:
#         base_query = base_query.where(Equipment.site_id.in_(site_id))
#     if activity_date is not None:
#         base_query = base_query.where(Equipment.activity_date == activity_date)
#     if is_meter_available is not None:
#         base_query = base_query.where(Equipment.is_meter_available == is_meter_available)
#     if start_date is not None:
#         base_query = base_query.where(Equipment.activity_date >= start_date)
#     if end_date is not None:
#         base_query = base_query.where(Equipment.activity_date <= end_date)
#     if search:
#         base_query = apply_search_filter(
#             base_query, Equipment, search, EQUIPMENT_SEARCH_FIELDS
#         )

#     # Apply status filter to final query
#     query = base_query
#     if status_id:
#         query = query.where(Equipment.status_id.in_(status_id))

#     # Collect available statuses (Ignore-Self)
#     status_rows = await get_available_statuses_with_counts(
#         db, base_query, service.model
#     )
#     available_statuses = [
#         StatusFilterOption(id=r[0], status_name=r[1], count=r[2]) for r in status_rows
#     ]

#     # Count total for pagination
#     count_query = select(func.count()).select_from(query.subquery())
#     total_count = (await db.execute(count_query)).scalar_one()

#     # Apply sorting and pagination
#     skip = (page - 1) * per_page
#     query = service._apply_eager_loading(
#         query
#     )  # Apply eager loading before sorting/pagination
#     if sort_by and hasattr(service.model, sort_by):
#         sort_column = getattr(service.model, sort_by)
#         if order == SortOrder.ASC:
#             query = query.order_by(asc(sort_column))
#         else:
#             query = query.order_by(desc(sort_column))
#     else:
#         query = query.order_by(desc(service.model.created_date))

#     query = query.offset(skip).limit(per_page)

#     # Execute
#     result = await db.execute(query)
#     items = result.unique().scalars().all()

#     # Ensure comments field is set for all items and load documents
#     for item in items:
#         try:
#             history = await comment_service.get_for_owner(
#                 db, owner_type="equipment", owner_id=item.id
#             )
#             item.comments = []  # List view efficiency - don't include full history
#             item.last_remark = history[-1].text if history else None
#             # Load documents for sub-equipments
#             await service._load_documents_for_sub_equipments(db, item)
#         except Exception as e:
#             logger.error(
#                 f"Error loading data for equipment {item.id}: {str(e)}", exc_info=True
#             )
#             item.comments = []
#             item.last_remark = None
#             for sub in item.sub_equipments:
#                 sub.media_documents = []

#     # Create the final paginated response with nested filters
#     response = create_paginated_response(items, total_count, page, per_page)
#     response.filters = Filters(
#         activity_status=StatusFilterCategory(
#             selected=status_id or [], options=available_statuses
#         ),
#         activity=ActivityTypeFilterCategory(
#             selected=[],
#             options=[ActivityTypeFilterOption(value="Equipment", count=total_count)],
#         ),
#         asset_type=AssetTypeFilterCategory(),
#         created_by=UserFilterCategory(),
#     )
#     return response


# # ============================================================================
# # 2. CREATE / UPDATE (Smart Workflow for Dashboard)
# # ============================================================================
# @router.post("/site/{site_id}", response_model=schemas.EquipmentOut)
# async def upsert_equipment(
#     site_id: int,
#     payload: schemas.EquipmentUpdate,
#     db: AsyncSession = Depends(get_db),
#     current_user: User = Depends(can_create_equipment),
# ):
#     """
#     Create/Update equipment via Site Dashboard.

#     **Permission:** Only SUPERVISOR role users can create or update equipment.
#     """
#     # Authorization: Only supervisors can create/update equipment
#     if current_user.role != UserRole.SUPERVISOR:
#         logger.warning(
#             f"Unauthorized equipment update attempt by user {current_user.id} "
#             f"with role {current_user.role}"
#         )
#         raise HTTPException(
#             status_code=http_status.HTTP_403_FORBIDDEN,
#             detail={
#                 "error": "unauthorized",
#                 "message": "Only supervisors can create or update equipment",
#                 "user_id": current_user.id,
#                 "site_id": site_id,
#                 "required_role": "SUPERVISOR",
#                 "user_role": str(current_user.role),
#             },
#         )

#     try:
#         logger.info(
#             f"Upserting equipment for site {site_id} by supervisor {current_user.id}"
#         )
#         return await service.create_or_update_equipment(
#             db, site_id=site_id, obj_in=payload, actor_id=current_user.id
#         )
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error(f"Unexpected error in upsert_equipment: {str(e)}", exc_info=True)
#         raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {str(e)}")


# # ============================================================================
# # 3. GET DETAILS BY ID (LEGACY TABLE-BASED FLOW - COMMENTED)
# # ============================================================================
# @router.get("/{pk_id}", response_model=schemas.EquipmentOut)
# async def get_equipment_by_id(
#     pk_id: int,
#     db: AsyncSession = Depends(get_db),
#     current_user: User = Depends(is_authenticated),
# ):
#     """Requirement: Get details by primary ID."""
#     try:
#         obj = await service.get_with_history(db, pk_id=pk_id)
#         if not obj:
#             raise HTTPException(404, "Equipment record not found")
#         return obj
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error(
#             f"Unexpected error in get_equipment_by_id {pk_id}: {str(e)}", exc_info=True
#         )
#         raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {str(e)}")


# # ============================================================================
# # 4. DELETE
# # ============================================================================
# @router.delete("/{pk_id}", status_code=http_status.HTTP_200_OK)
# async def delete_equipment(
#     pk_id: int,
#     db: AsyncSession = Depends(get_db),
#     current_user: User = Depends(can_create_equipment),
# ):
#     """Soft deletes an Equipment record and its comments ONLY if it is a Draft."""
#     try:
#         db_obj = await service.get(db, pk_id=pk_id)
#         if not db_obj:
#             raise HTTPException(404, "Equipment record not found")

#         if db_obj.status_id != 3:
#             raise HTTPException(400, "Only draft records can be deleted.")

#         await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
#         comments = await comment_service.get_for_owner(
#             db, owner_type="equipment", owner_id=pk_id
#         )
#         for c in comments:
#             await comment_service.delete(db, pk_id=c.id, actor_id=current_user.id)

#         return {"message": "Draft Equipment record successfully deleted."}
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error(f"Unexpected error in delete_equipment {pk_id}: {str(e)}", exc_info=True)
#         raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {str(e)}")


# # ============================================================================
# # 5. DELETE SUB-EQUIPMENT
# # ============================================================================
# @router.delete("/sub-equipments/{sub_id}", status_code=http_status.HTTP_200_OK)
# async def delete_sub_equipment(
#     sub_id: int,
#     db: AsyncSession = Depends(get_db),
#     current_user: User = Depends(can_create_equipment),
# ):
#     """Hard-deletes a single sub-equipment and all its documents (Azure + DB). Draft only."""
#     try:
#         await service.delete_sub_equipment(db, sub_id=sub_id, actor_id=current_user.id)
#         return {"message": "Sub-equipment deleted successfully."}
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error(
#             f"Unexpected error in delete_sub_equipment {sub_id}: {str(e)}", exc_info=True
#         )
#         raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {str(e)}")


# # ============================================================================
# # 6. GET SITE EQUIPMENT (LEGACY TABLE-BASED FLOW - COMMENTED)
# # ============================================================================
# @router.get("/site/{site_id}", response_model=List[schemas.EquipmentOut])
# async def get_site_equipment(
#     site_id: int,
#     db: AsyncSession = Depends(get_db),
#     current_user: User = Depends(is_authenticated),
# ):
#     """
#     Returns a LIST of all equipment records for a specific site,
#     ordered by most recent activity date.
#     """
#     logger.info(f"Fetching all equipment records for Site ID: {site_id}")

#     try:
#         # Call the correct service method that returns a list
#         records = await service.list_records(db, site_id=site_id)

#         if not records:
#             return []  # Return an empty list, which is the correct response

#         # The list_records service already handles initializing comments to []
#         # to prevent response validation errors.
#         return records
#     except Exception as e:
#         logger.error(
#             f"Unexpected error in get_site_equipment {site_id}: {str(e)}", exc_info=True
#         )
#         raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {str(e)}")


# # ============================================================================
# # 7. GET SUB-EQUIPMENT TYPES
# # ============================================================================
# @router.get("/meta/sub-equipment-types", response_model=List[str])
# async def get_types(current_user: User = Depends(is_authenticated)):
#     """Get list of supported sub-equipment types."""
#     return [t.value for t in SubEquipmentType]
