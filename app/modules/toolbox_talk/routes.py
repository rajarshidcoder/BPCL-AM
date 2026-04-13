import logging
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status as http_status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select, func

from app.core.database import get_db
from app.core.pagination import create_paginated_response
from app.core.enums import ActivityPermissions, DRSActivityType
from app.modules.common.base_schemas import PaginatedResponse, Filters, StatusFilterCategory, StatusFilterOption, ActivityTypeFilterCategory, ActivityTypeFilterOption, AssetTypeFilterCategory, UserFilterCategory
from app.modules.common.base_service import SortOrder, get_available_statuses_with_counts
from app.modules.users.models import User
from . import schemas
from .services import service

from ..auth.service import require_permission, get_current_active_user
from app.modules.common.search import apply_search_filter

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Search configuration (Open/Closed Principle)
# ---------------------------------------------------------------------------
TOOLBOX_TALK_SEARCH_FIELDS: list[str] = [
    "work_permit_no",
    "activity_details",
    "activity_type",
    "hazard_description",
    "control_measures",
    "remarks",
    "last_remark",
    "created_by__full_name",
    "updated_by__full_name",
    
]
router = APIRouter()

# --- Permissions ---
# Only Supervisors and Contractors can submit/edit Toolbox Talks
can_submit_tbt = require_permission(ActivityPermissions.SUBMIT_TOOLBOX_TALK)
is_authenticated = get_current_active_user


@router.post("/site/{site_id}", response_model=schemas.ToolboxTalkOut)
async def save_or_submit_toolbox(
        site_id: int,
        payload: schemas.ToolboxTalkUpdate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_submit_tbt)
):
    """
    Primary endpoint for the Toolbox Talk UI.
    - If payload.is_final_submit is False: Saves as DRAFT (Status 3).
    - If payload.is_final_submit is True: Saves as SUBMITTED (Status 5) and locks the record.
    """
    action = "SUBMITTING" if payload.is_final_submit else "SAVING DRAFT"
    logger.info(f"ROUTER_TBT: User '{current_user.email}' is {action} for Site ID {site_id}")

    try:
        # The service handles the 'Create if not exists' logic automatically
        return await service.create_or_update_toolbox(
            db,
            site_id=site_id,
            obj_in=payload,
            actor_id=current_user.id
        )

    except ValueError as e:
        logger.warning(f"ROUTER_TBT: Validation Error: {str(e)}")
        raise HTTPException(status_code=http_status.HTTP_400_BAD_REQUEST, detail=str(e))

    except HTTPException as e:
        # Re-raise the lock error (400) if the talk is already submitted
        raise e

    except Exception as e:
        logger.exception(f"ROUTER_TBT: Unexpected Error: {str(e)}")
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error during Toolbox Talk processing."
        )

@router.get("/meta/activity-types", response_model=list[str])
async def get_activity_types(
        site_id: Optional[int] = Query(None, description="The site ID to fetch allowed activities for"),
        db: AsyncSession = Depends(get_db)
):
    """
    Returns the list of allowed activities for the Toolbox Talk dropdown.
    If site_id is provided, it fetches activities from the database linked to the site's asset.
    Otherwise, it returns the default DRS activity types.
    """
    if site_id:
        try:
            return await service.get_activity_types_for_site(db, site_id)
        except Exception as e:
            logger.error(f"Error fetching activity types for site {site_id}: {str(e)}")
            # Fallback to default if site lookup fails
            pass
            
    return [activity.value for activity in DRSActivityType]


@router.get("/site/{site_id}", response_model=List[schemas.ToolboxTalkOut])
async def get_toolbox_talks_for_site(
        site_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """
    Retrieves all Toolbox Talks for a site, ordered by most recent date.
    This is used by the frontend to show the history list on the site dashboard.
    """
    logger.debug(f"ROUTER_TBT: Fetching all talks for Site ID {site_id}")

    # We should use list_talks here because a site can have multiple talks on different dates
    db_objs = await service.list_talks(db, site_id=site_id)

    if not db_objs:
        logger.info(f"ROUTER_TBT: No records found for Site ID {site_id}.")
        return []

    return db_objs

@router.get("", response_model=PaginatedResponse[schemas.ToolboxTalkOut])
async def list_toolbox_talks(
        db: AsyncSession = Depends(get_db),
        site_id: Optional[List[int]] = Query(None, description="Filter by site ID(s). Repeat param for multiple (e.g., '?site_id=1&site_id=2')"),
        activity_type: Optional[List[str]] = Query(None, description="Filter by activity type(s). Repeat param for multiple (e.g., '?activity_type=Install+DRS&activity_type=Create+Equipment')"),
        status_id: Optional[List[int]] = Query(None, description="Filter by status ID(s). Repeat param for multiple (e.g., '?status_id=1&status_id=2')"),
        start_date: Optional[date] = Query(None, description="Filter by start date (talk_date >=)"),
        end_date: Optional[date] = Query(None, description="Filter by end date (talk_date <=)"),
        search: Optional[str] = Query(None, description="Search by work permit number or activity details"),
        sort_by: Optional[str] = Query("talk_date", description="Field to sort by (id, talk_date, created_date, updated_date)"),
        order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
        page: int = Query(1, ge=1, description="Page number (1-indexed)"),
        per_page: int = Query(10, ge=1, le=1000, description="Items per page"),
        current_user: User = Depends(is_authenticated)
):
    """
    Retrieves a paginated list of toolbox talks with comprehensive filtering, sorting, and search.
    """
    try:
        # 1. Base Query with soft-delete filter
        query = select(service.model).where(service.model.is_deleted == 0)
        
        # 2. Apply Filters
        if site_id:
            query = query.where(service.model.site_id.in_(site_id))
        if activity_type:
            query = query.where(service.model.activity_type.in_(activity_type))
        if status_id:
            query = query.where(service.model.status_id.in_(status_id))
        if start_date:
            query = query.where(service.model.talk_date >= start_date)
        if end_date:
            query = query.where(service.model.talk_date <= end_date)
        
        query = apply_search_filter(query, service.model, search, TOOLBOX_TALK_SEARCH_FIELDS)

        # 3. Count Total (Simplified, no subquery if not strictly needed, but subquery is safer for grouped queries)
        # Using a fresh query for count to avoid eager load conflicts
        count_query = select(func.count(service.model.id)).where(service.model.is_deleted == 0)
        if site_id: count_query = count_query.where(service.model.site_id.in_(site_id))
        if activity_type: count_query = count_query.where(service.model.activity_type.in_(activity_type))
        if status_id: count_query = count_query.where(service.model.status_id.in_(status_id))
        if start_date: count_query = count_query.where(service.model.talk_date >= start_date)
        if end_date: count_query = count_query.where(service.model.talk_date <= end_date)
        count_query = apply_search_filter(count_query, service.model, search, TOOLBOX_TALK_SEARCH_FIELDS)
        
        total_count = (await db.execute(count_query)).scalar_one()

        # 4. Sorting & Pagination
        # --- Validate sort_by field ---
        ALLOWED_SORT_FIELDS = {"id", "talk_date", "created_date", "updated_date"}
        if sort_by not in ALLOWED_SORT_FIELDS:
            sort_by = "talk_date"
        
        skip = (page - 1) * per_page
        query = service._apply_eager_loading(query)
        query = service._apply_sorting(query, sort_by, order)
        query = query.offset(skip).limit(per_page)

        # 5. Execute Main Data Query
        result = await db.execute(query)
        items = result.unique().scalars().all()

        # 6. Load Supplemental Data (Documents)
        for item in items:
            await service._load_documents(db, item)

        # 7. Compute Filter Options (Dynamic Counts)
        # Status counts
        status_base_query = select(service.model).where(service.model.is_deleted == 0)
        if site_id: status_base_query = status_base_query.where(service.model.site_id.in_(site_id))
        if activity_type: status_base_query = status_base_query.where(service.model.activity_type.in_(activity_type))
        if start_date: status_base_query = status_base_query.where(service.model.talk_date >= start_date)
        if end_date: status_base_query = status_base_query.where(service.model.talk_date <= end_date)
        status_base_query = apply_search_filter(status_base_query, service.model, search, TOOLBOX_TALK_SEARCH_FIELDS)
        
        status_rows = await get_available_statuses_with_counts(db, status_base_query, service.model)
        available_statuses = [StatusFilterOption(id=r[0], status_name=r[1], count=r[2]) for r in status_rows]

        # Activity type counts
        at_count_query = (
            select(service.model.activity_type, func.count().label("cnt"))
            .where(service.model.is_deleted == 0)
        )
        if site_id: at_count_query = at_count_query.where(service.model.site_id.in_(site_id))
        if status_id: at_count_query = at_count_query.where(service.model.status_id.in_(status_id))
        if start_date: at_count_query = at_count_query.where(service.model.talk_date >= start_date)
        if end_date: at_count_query = at_count_query.where(service.model.talk_date <= end_date)
        at_count_query = apply_search_filter(at_count_query, service.model, search, TOOLBOX_TALK_SEARCH_FIELDS)
        at_count_query = at_count_query.group_by(service.model.activity_type).order_by(service.model.activity_type)
        
        at_result = await db.execute(at_count_query)
        available_activity_types = [
            ActivityTypeFilterOption(value=r[0], count=r[1]) for r in at_result.fetchall() if r[0]
        ]

        # 8. Construct Response
        response = create_paginated_response(items, total_count, page, per_page)
        response.filters = Filters(
            activity_status=StatusFilterCategory(selected=status_id or [], options=available_statuses),
            activity=ActivityTypeFilterCategory(selected=activity_type or [], options=available_activity_types),
        )
        return response

    except Exception as e:
        await db.rollback()
        logger.error(f"Failed listing toolbox talks: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Internal server error during Toolbox Talk listing."
        )


@router.get("/{pk_id}", response_model=schemas.ToolboxTalkOut)
async def get_toolbox_talk_details(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """
    Requirement 4: Get details by ID.
    Used for the 'View Details' or 'Download' feature.
    """
    db_obj = await service.get(db, pk_id=pk_id, with_relations=True)
    if not db_obj:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Toolbox Talk not found")
    
    # Load documents before returning
    await service._load_documents(db, db_obj)
    
    return db_obj


@router.delete("/{pk_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_toolbox_talk(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_submit_tbt)  # Only Supervisors/Admins
):
    """
    Requirement 3: Delete (Soft Delete).
    """
    success = await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
    if not success:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Toolbox Talk not found")

    # Remember to commit the soft delete!
    await db.commit()
    return None