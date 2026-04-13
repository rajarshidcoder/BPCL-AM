import logging
from datetime import date
from typing import List, Optional, Dict

from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy import select, func, asc, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.pagination import create_paginated_response
from app.modules.common.base_schemas import PaginatedResponse
from app.core.enums import ActivityPermissions
from app.modules.common.base_service import SortOrder, get_available_statuses_with_counts
from app.modules.common.base_schemas import Filters, StatusFilterOption, StatusFilterCategory, AssetTypeFilterCategory, UserFilterCategory

from app.modules.users.models import User
from app.modules.comments.service import service as comment_service
from app.modules.common.search import apply_search_filter
from . import schemas
from .models import Commissioning
from .services import commissioning_service as service
from ..auth.service import require_permission, get_current_active_user

logger = logging.getLogger(__name__)
router = APIRouter()

# ---------------------------------------------------------------------------
# Search configuration (Open/Closed Principle)
# ---------------------------------------------------------------------------
# Extend this list to make additional columns searchable.
# apply_search_filter (imported from common) never needs to change.
# ---------------------------------------------------------------------------
COMMISSIONING_SEARCH_FIELDS: list[str] = [
    "meter_serial_number",
]

is_authenticated = get_current_active_user
can_submit = require_permission(ActivityPermissions.SUBMIT_COMMISSIONING)


# 1. MASTER LIST (Admin/History View)
@router.get("", response_model=PaginatedResponse[schemas.CommissioningOut])
async def list_all_commissioning(
        activity_date: Optional[date] = Query(None, description="Filter by activity date"),
        site_id: List[int] = Query(None, description="Filter by site IDs (supports multiple values)"),
        status_id: List[int] = Query(None, description="Filter by status IDs (supports multiple values)"),
        start_date: Optional[date] = Query(None, description="Filter by start date (activity_date >=)"),
        end_date: Optional[date] = Query(None, description="Filter by end date (activity_date <=)"),
        search: Optional[str] = Query(None, description="Search functionality"),
        sort_by: Optional[str] = Query("activity_date", description="Field to sort by (id, activity_date, created_date, updated_date)"),
        order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
        page: int = Query(1, ge=1, description="Page number (1-indexed)"),
        per_page: int = Query(10, ge=1, le=1000, description="Items per page"),
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """
    Retrieves a paginated list of commissioning records with comprehensive filtering, sorting, and search.
    
    Query Parameters:
        - activity_date: Filter by activity date
        - site_id: Filter by site ID
        - status_id: Filter by status ID
        - start_date: Filter by start date (activity_date >=)
        - end_date: Filter by end date (activity_date <=)
        - search: Search functionality
        - sort_by: Field to sort by (default: activity_date)
        - order: Sort order - asc or desc (default: desc)
        - page: Page number (1-indexed)
        - per_page: Items per page (max 1000)
    
    Returns:
        - items: List of commissioning records for the current page
        - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
    """
    # Build base query WITHOUT status filter (for available_statuses — ignore-self)
    base_query = select(Commissioning).where(Commissioning.is_deleted == 0)

    # Draft visibility: only the creator can see their own drafts (status_id=3)
    base_query = base_query.where(
        (Commissioning.status_id != 3) | (Commissioning.created_by == current_user.id)
    )
    if site_id:
        base_query = base_query.where(Commissioning.site_id.in_(site_id))
    if activity_date:
        base_query = base_query.where(Commissioning.activity_date == activity_date)
    if start_date:
        base_query = base_query.where(Commissioning.activity_date >= start_date)
    if end_date:
        base_query = base_query.where(Commissioning.activity_date <= end_date)
    if search:
        base_query = apply_search_filter(base_query, Commissioning, search, COMMISSIONING_SEARCH_FIELDS)

    # Apply status filter to final query
    query = base_query
    if status_id:
        query = query.where(Commissioning.status_id.in_(status_id))

    # Collect available statuses (Ignore-Self)
    from app.modules.common.base_schemas import StatusFilterOption, StatusFilterCategory
    status_rows = await get_available_statuses_with_counts(db, base_query, Commissioning)
    available_statuses = [StatusFilterOption(id=r[0], status_name=r[1], count=r[2]) for r in status_rows]

    # Count total
    count_query = select(func.count()).select_from(query.subquery())
    total_count = (await db.execute(count_query)).scalar_one()

    # Apply pagination and sorting
    skip = (page - 1) * per_page
    query = service._apply_eager_loading(query)
    query = service._apply_sorting(query, sort_by, order)
    query = query.offset(skip).limit(per_page)

    # Execute and return
    result = await db.execute(query)
    items = result.unique().scalars().all()

    # Ensure comments field is set and load documents for all items
    for item in items:
        try:
            history = await comment_service.get_for_owner(db, owner_type="commissioning", owner_id=item.id)
            item.comments = []  # List view efficiency - don't include full history
            item.last_remark = history[-1].text if history else None
            # Load document objects for each item
            await service._load_documents(db, item)
        except Exception as e:
            logger.error(f"Error loading data for commissioning {item.id}: {str(e)}", exc_info=True)
            item.comments = []
            item.last_remark = None
            item.image_documents = []
            item.meter_image_documents = []
            item.report_documents = []

    # Create the final paginated response with cascading filters
    from app.modules.common.base_schemas import Filters, ActivityTypeFilterCategory, ActivityTypeFilterOption
    response = create_paginated_response(items, total_count, page, per_page)
    response.filters = Filters(
        activity_status=StatusFilterCategory(
            selected=status_id or [],
            options=available_statuses
        ),
        activity=ActivityTypeFilterCategory(
            selected=[],
            options=[ActivityTypeFilterOption(value="Commissioning", count=total_count)]
        ),
        asset_type=AssetTypeFilterCategory(),
        created_by=UserFilterCategory()
    )
    return response


# 2. SITE DASHBOARD LOADER
@router.get("/site/{site_id}", response_model=schemas.CommissioningOut)
async def get_site_commissioning(
        site_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """
    Fetches the unique commissioning record for a site.
    If no record exists, returns 204 No Content so frontend shows empty form.
    """
    logger.info(f"ROUTER: Fetching current state for Site {site_id}")
    obj = await service.get_by_site_id(db, site_id=site_id)
    if not obj:
        raise HTTPException(status_code=status.HTTP_204_NO_CONTENT)

    return await service.get_with_history(db, pk_id=obj.id)


# 3. SMART UPSERT (The Intelligent Data Collector)
@router.post("/site/{site_id}", response_model=schemas.CommissioningOut)
async def upsert_commissioning(
        site_id: int,
        payload: schemas.CommissioningUpdate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_submit)
):
    """
    Upserts technical data.
    Status is automatically calculated:
    - Incomplete Data -> Draft (3)
    - Complete + No PESO -> Submitted (4)
    - Complete + PESO Ready -> Submitted to TPI (5)
    """
    logger.info(f"ROUTER: {current_user.email} updating commissioning data for Site {site_id}")
    return await service.create_or_update_commissioning(
        db, site_id=site_id, obj_in=payload, actor_id=current_user.id
    )


# 4. DETAIL VIEW (By ID)
@router.get("/{pk_id}", response_model=schemas.CommissioningOut)
async def get_commissioning_by_id(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Fetches a specific record by primary key, including full remark history."""
    obj = await service.get_with_history(db, pk_id=pk_id)
    if not obj:
        raise HTTPException(status_code=404, detail="Commissioning record not found")
    return obj


# 5. DELETE (Hard Delete if Draft)
@router.delete("/{pk_id}", status_code=status.HTTP_200_OK)
async def delete_commissioning_record(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_submit)
):
    """
    Permanently deletes a commissioning log ONLY if it is still a Draft (Status 3).
    Includes hard cleanup of associated remarks.
    """
    db_obj = await service.get(db, pk_id=pk_id)
    if not db_obj:
        raise HTTPException(404, "Record not found")

    # Business Rule: Lock deletion once it leaves draft state
    if db_obj.status_id != 3:
        raise HTTPException(400, "Only draft records can be deleted to maintain audit integrity.")

    # 1. Remove associated comments (Hard Delete)
    comments = await comment_service.get_for_owner(db, owner_type="commissioning", owner_id=pk_id)
    for c in comments:
        await db.delete(c)

    # 2. Remove the activity itself (Hard Delete as requested)
    await db.delete(db_obj)

    await db.commit()
    logger.info(f"ROUTER: Record ID {pk_id} and history hard-deleted by {current_user.email}")
    return {"message": "Commissioning draft and history successfully removed."}
# import logging
# from datetime import date
# from typing import List, Optional
#
# from fastapi import APIRouter, Depends, HTTPException, status, Query
# from sqlalchemy.ext.asyncio import AsyncSession
# from app.modules.comments.service import service as comment_service
# from app.core.database import get_db
# from app.core.enums import ActivityPermissions
# from app.modules.users.models import User
# from . import schemas
# from .services import commissioning_service as service
# from ..auth.service import require_permission, get_current_active_user
#
# logger = logging.getLogger(__name__)
# router = APIRouter()
#
# is_authenticated = get_current_active_user
# can_submit = require_permission(ActivityPermissions.SUBMIT_COMMISSIONING)
#
#
# # 1. GLOBAL LIST & FILTERS
# @router.get("", response_model=List[schemas.CommissioningOut])
# async def list_all_commissioning(
#         activity_date: Optional[date] = Query(None, description="Filter by activity date"),
#         site_id: Optional[int] = Query(None),
#         skip: int = 0, limit: int = 100,
#         db: AsyncSession = Depends(get_db),
#         current_user: User = Depends(is_authenticated)
# ):
#     """Fetches all records with optional date and site filters."""
#     return await service.list_records(db, site_id=site_id, activity_date=activity_date, skip=skip, limit=limit)
#
#
# # 2. SITE-SPECIFIC DASHBOARD LIST
# @router.get("/site/{site_id}", response_model=List[schemas.CommissioningOut])
# async def get_site_commissioning_history(
#         site_id: int,
#         db: AsyncSession = Depends(get_db),
#         current_user: User = Depends(is_authenticated)
# ):
#     """
#     Returns a LIST of all daily commissioning logs for a specific site.
#     Ordered by most recent date. This fixes the AttributeError.
#     """
#     logger.info(f"ROUTER: Fetching commissioning logs for Site ID: {site_id}")
#     records = await service.list_records(db, site_id=site_id)
#     return records if records else []
#
#
# # 3. SMART UPSERT (Draft/Submit by Date)
# @router.post("/site/{site_id}", response_model=schemas.CommissioningOut)
# async def upsert_commissioning(
#         site_id: int,
#         payload: schemas.CommissioningUpdate,
#         db: AsyncSession = Depends(get_db),
#         current_user: User = Depends(can_submit)
# ):
#     """
#     Creates or updates a daily commissioning record.
#     Implements date-locking and project timeline validation.
#     """
#     logger.info(f"ROUTER: {current_user.email} submitting record for Site {site_id} on {payload.activity_date}")
#     return await service.create_or_update_commissioning(db, site_id=site_id, obj_in=payload, actor_id=current_user.id)
#
#
# # 4. GET DETAILS BY ID
# @router.get("/{pk_id}", response_model=schemas.CommissioningOut)
# async def get_commissioning_by_id(
#         pk_id: int,
#         db: AsyncSession = Depends(get_db),
#         current_user: User = Depends(is_authenticated)
# ):
#     """Fetches a specific record by its primary key, including full history."""
#     obj = await service.get_with_history(db, pk_id=pk_id)
#     if not obj:
#         raise HTTPException(status_code=404, detail="Commissioning record not found")
#     return obj
#
#
# # 5. DELETE
# @router.delete("/{pk_id}", status_code=status.HTTP_200_OK)
# async def delete_commissioning_record(
#         pk_id: int,
#         db: AsyncSession = Depends(get_db),
#         current_user: User = Depends(can_submit)
# ):
#     """Soft deletes a Commissioning record and its comments ONLY if it is a Draft."""
#     db_obj = await service.get(db, pk_id=pk_id)
#     if not db_obj:
#         raise HTTPException(404, "Commissioning record not found")
#
#     if db_obj.status_id != 3:
#         raise HTTPException(400, "Only draft records can be deleted.")
#
#     await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
#     comments = await comment_service.get_for_owner(db, owner_type="commissioning", owner_id=pk_id)
#     for c in comments:
#         await comment_service.delete(db, pk_id=c.id, actor_id=current_user.id)
#
#     await db.commit()
#     return {"message": "Draft Commissioning record successfully deleted."}