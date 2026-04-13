import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy import select, func, asc, desc
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional
from datetime import date

from app.core.database import get_db
from app.core.pagination import create_paginated_response
from app.modules.common.base_schemas import PaginatedResponse
from app.core.enums import ActivityPermissions
from app.modules.common.base_service import SortOrder
from app.modules.common.base_service import SortOrder, get_available_statuses_with_counts
from app.modules.common.base_schemas import Filters, StatusFilterOption, StatusFilterCategory, AssetTypeFilterCategory, UserFilterCategory
from app.modules.users.models import User
from . import schemas
from .models import NitrogenPurging
from .services import purging_service as service
from ..auth.service import require_permission, get_current_active_user
from app.modules.comments.service import service as comment_service
from app.modules.common.search import apply_search_filter

logger = logging.getLogger(__name__)
router = APIRouter()

# ---------------------------------------------------------------------------
# Search configuration (Open/Closed Principle)
# ---------------------------------------------------------------------------
# Extend this list to make additional columns searchable.
# apply_search_filter (imported from common) never needs to change.
# ---------------------------------------------------------------------------
NITROGEN_PURGING_SEARCH_FIELDS: list[str] = [
    # No freetext String columns currently — add column names here when available.
]

is_authenticated = get_current_active_user
can_submit = require_permission(ActivityPermissions.SUBMIT_NITROGEN_PURGING)

@router.get("", response_model=PaginatedResponse[schemas.NitrogenPurgingOut])
async def list_purging_records(
    activity_date: Optional[date] = Query(None, description="Filter by activity date"),
    site_id: List[int] = Query(None, description="Filter by site ID(s) - supports multiple values"),
    status_id: List[int] = Query(None, description="Filter by status ID(s) - supports multiple values"),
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
    Retrieves a paginated list of nitrogen purging records with comprehensive filtering, sorting, and search.
    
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
        - items: List of nitrogen purging records for the current page
        - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
    """
    # Build base query WITHOUT status filter (for available_statuses — ignore-self)
    base_query = select(NitrogenPurging).where(NitrogenPurging.is_deleted == 0)

    # Draft visibility: only the creator can see their own drafts (status_id=3)
    base_query = base_query.where(
        (NitrogenPurging.status_id != 3) | (NitrogenPurging.created_by == current_user.id)
    )
    if site_id:
        base_query = base_query.where(NitrogenPurging.site_id.in_(site_id))
    if activity_date:
        base_query = base_query.where(NitrogenPurging.activity_date == activity_date)
    if start_date:
        base_query = base_query.where(NitrogenPurging.activity_date >= start_date)
    if end_date:
        base_query = base_query.where(NitrogenPurging.activity_date <= end_date)
    if search:
        base_query = service._apply_search(base_query, search)

    # Collect available statuses (Ignore-Self)
    status_rows = await get_available_statuses_with_counts(db, base_query, NitrogenPurging)
    available_statuses = [StatusFilterOption(id=r[0], status_name=r[1], count=r[2]) for r in status_rows]

    # Apply status filter to final query
    query = base_query
    if status_id:
        query = query.where(NitrogenPurging.status_id.in_(status_id))

    # Count total for pagination
    count_query = select(func.count()).select_from(query.subquery())
    total_count = (await db.execute(count_query)).scalar_one()

    # Apply pagination and sorting
    skip = (page - 1) * per_page
    query = service._apply_eager_loading(query)
    
    # Apply sorting
    if sort_by and hasattr(NitrogenPurging, sort_by):
        sort_column = getattr(NitrogenPurging, sort_by)
        if order == SortOrder.ASC:
            query = query.order_by(asc(sort_column))
        else:
            query = query.order_by(desc(sort_column))
    else:
        query = query.order_by(desc(NitrogenPurging.activity_date)) # Changed from purging_date to activity_date to match existing sort_by default

    # Apply pagination
    query = query.offset(skip).limit(per_page)

    # Execute and return
    result = await db.execute(query)
    items = result.unique().scalars().all()

    # Ensure comments field is set for all items and load documents
    for item in items:
        try:
            history = await comment_service.get_for_owner(db, owner_type="nitrogen_purging", owner_id=item.id)
            item.comments = []  # List view efficiency - don't include full history
            item.last_remark = history[-1].text if history else None
            await service._load_documents(db, item)
        except Exception as e:
            logger.error(f"Error loading data for nitrogen_purging {item.id}: {str(e)}", exc_info=True)
            item.comments = []
            item.last_remark = None
            item.image_documents = []
            item.report_documents = []

    # Create the final paginated response with nested filters
    from app.modules.common.base_schemas import Filters, ActivityTypeFilterCategory, ActivityTypeFilterOption
    response = create_paginated_response(items, total_count, page, per_page)
    response.filters = Filters(
        activity_status=StatusFilterCategory(
            selected=status_id or [],
            options=available_statuses
        ),
        activity=ActivityTypeFilterCategory(
            selected=[],
            options=[ActivityTypeFilterOption(value="Nitrogen Purging", count=total_count)]
        ),
        asset_type=AssetTypeFilterCategory(),
        created_by=UserFilterCategory()
    )
    return response

@router.post("/site/{site_id}", response_model=schemas.NitrogenPurgingOut)
async def upsert_purging(
    site_id: int, payload: schemas.NitrogenPurgingUpdate, 
    db: AsyncSession = Depends(get_db), current_user: User = Depends(can_submit)
):
    """Requirement: Create / Update (Draft or Final)."""
    try:
        return await service.create_or_update_purging(db, site_id=site_id, obj_in=payload, actor_id=current_user.id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in upsert_purging: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.get("/{pk_id}", response_model=schemas.NitrogenPurgingOut)
async def get_purging_by_id(pk_id: int, db: AsyncSession = Depends(get_db), current_user: User = Depends(is_authenticated)):
    """Requirement: Get details by ID."""
    try:
        obj = await service.get_with_history(db, pk_id=pk_id)
        if not obj: raise HTTPException(404)
        return obj
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_purging_by_id {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.delete("/{pk_id}", status_code=status.HTTP_200_OK)
async def delete_purging_record(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_submit)
):
    """Soft deletes a Nitrogen Purging record and its comments ONLY if it is a Draft."""
    try:
        db_obj = await service.get(db, pk_id=pk_id)
        if not db_obj:
            raise HTTPException(404, "Nitrogen Purging record not found")

        if db_obj.status_id != 3:
            raise HTTPException(400, "Only draft records can be deleted.")

        await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
        comments = await comment_service.get_for_owner(db, owner_type="nitrogen_purging", owner_id=pk_id)
        for c in comments:
            await comment_service.delete(db, pk_id=c.id, actor_id=current_user.id)

        # await db.commit()
        return {"message": "Draft Nitrogen Purging record successfully deleted."}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_purging_record {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )