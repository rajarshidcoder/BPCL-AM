import logging
from fastapi import APIRouter, Depends, HTTPException, status as http_status, Query
from sqlalchemy import select, or_, func, asc, desc
from typing import List, Optional
from datetime import date
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.pagination import create_paginated_response
from app.modules.common.base_schemas import PaginatedResponse
from app.modules.common.base_service import SortOrder, get_available_statuses_with_counts
from app.modules.common.base_schemas import Filters, StatusFilterOption, StatusFilterCategory, AssetTypeFilterCategory, UserFilterCategory
from app.modules.users.models import User
from app.modules.comments.service import service as comment_service
from app.modules.sites.models import Site
from app.modules.projects.models import Project
from app.core.enums import InstallDRSSubActivity, ActivityPermissions
from . import schemas
from .models import InstallDRS
from .services import service
from ..auth.service import get_current_active_user, require_permission
from app.modules.common.search import apply_search_filter

logger = logging.getLogger(__name__)
router = APIRouter()

# ---------------------------------------------------------------------------
# Search configuration (Open/Closed Principle)
# ---------------------------------------------------------------------------
# Extend this list to make additional columns searchable.
# apply_search_filter (imported from common) never needs to change.
# ---------------------------------------------------------------------------
INSTALL_DRS_SEARCH_FIELDS: list[str] = [
    "sub_activity_type",
    "remarks",
    "last_remark",
    "installation_date",
    "created_date",
    "updated_date",
    "created_by",
    "updated_by",
    "created_by__full_name",
    "updated_by__full_name",
    
]


# --- Permissions ---
can_submit_activity = require_permission(ActivityPermissions.SUBMIT_INSTALL_DRS)
is_authenticated = get_current_active_user

@router.get("", response_model=PaginatedResponse[schemas.InstallDRSOut])
async def list_install_drs_activities(
    db: AsyncSession = Depends(get_db),
    asset_id: List[int] = Query(None, description="Filter by asset ID(s) - supports multiple values"),
    site_id: List[int] = Query(None, description="Filter by site ID(s) - supports multiple values"),
    sub_activity_type: Optional[List[str]] = Query(None, description="Filter by sub-activity type(s). Repeat param for multiple (e.g., '?sub_activity_type=Civil+work&sub_activity_type=Earthing')"),
    status_id: List[int] = Query(None, description="Filter by status ID(s). Repeat param for multiple (e.g., '?status_id=1&status_id=2')"),
    start_date: Optional[date] = Query(None, description="Filter by start date (installation_date >=)"),
    end_date: Optional[date] = Query(None, description="Filter by end date (installation_date <=)"),
    search: Optional[str] = Query(None, description="Search across sub_activity_type and other fields"),
    sort_by: Optional[str] = Query("installation_date", description="Field to sort by (id, installation_date, created_date, updated_date)"),
    order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    per_page: int = Query(10, ge=1, le=1000, description="Items per page"),
    current_user: User = Depends(is_authenticated)
):
    """
    Retrieves a paginated list of Install DRS activities with comprehensive filtering, sorting, and search.
    
    Query Parameters:
        - asset_id: Filter by asset ID (automatically joins through site->project->asset)
        - site_id: Filter by site ID
        - sub_activity_type: Filter by sub-activity type
        - status_id: Filter by status ID
        - start_date: Filter by start date (installation_date >=)
        - end_date: Filter by end date (installation_date <=)
        - search: Search across multiple text fields (sub_activity_type, etc.)
        - sort_by: Field to sort by (default: installation_date)
        - order: Sort order - asc or desc (default: desc)
        - page: Page number (1-indexed)
        - per_page: Items per page (max 1000)
    
    Returns:
        - items: List of Install DRS activities for the current page
        - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
        
    Example:
        GET /install-drs?asset_id=1&status_id=1&search=Civil&page=1&per_page=50
    """
    try:
        # Build core query with filters that apply globally
        core_query = select(InstallDRS).where(InstallDRS.is_deleted == 0)

        # Draft visibility: only the creator can see their own drafts (status_id=3)
        core_query = core_query.where(
            (InstallDRS.status_id != 3) | (InstallDRS.created_by == current_user.id)
        )
        if site_id:
            core_query = core_query.where(InstallDRS.site_id.in_(site_id))
        if asset_id:
            # Join with Site and Project to filter by asset_id
            core_query = core_query.join(Site, InstallDRS.site_id == Site.id).join(Project, Site.project_id == Project.id)
            core_query = core_query.where(Project.asset_id.in_(asset_id))
        if start_date:
            core_query = core_query.where(InstallDRS.installation_date >= start_date)
        if end_date:
            core_query = core_query.where(InstallDRS.installation_date <= end_date)

        # Apply search across INSTALL_DRS_SEARCH_FIELDS before branching so all
        # derived queries (status counts, sub-activity counts, data) are filtered.
        core_query = apply_search_filter(core_query, InstallDRS, search, INSTALL_DRS_SEARCH_FIELDS)

        # 1. Base query for Status options (ignores status_id filter, applies sub_activity_type)
        status_base_query = core_query
        if sub_activity_type:
            status_base_query = status_base_query.where(InstallDRS.sub_activity_type.in_(sub_activity_type))

        # 2. Base query for Sub-Activity options (ignores sub_activity_type filter, applies status_id)
        sub_activity_base_query = core_query
        if status_id:
            sub_activity_base_query = sub_activity_base_query.where(InstallDRS.status_id.in_(status_id))

        # 3. Final query for data fetch (applies all filters)
        query = status_base_query
        if status_id:
            query = query.where(InstallDRS.status_id.in_(status_id))

        # Collect available statuses (Ignore-Self)
        from app.modules.common.base_schemas import StatusFilterOption, StatusFilterCategory, SubActivityTypeFilterOption, SubActivityTypeFilterCategory
        from app.modules.common.base_service import get_available_statuses_with_counts, get_available_sub_activity_types_with_counts
        
        status_rows = await get_available_statuses_with_counts(db, status_base_query, InstallDRS)
        available_statuses = [StatusFilterOption(id=r[0], status_name=r[1], count=r[2]) for r in status_rows]

        # Calculate sub_activity counts dynamically (Ignore-Self)
        sub_activity_rows = await get_available_sub_activity_types_with_counts(db, sub_activity_base_query, InstallDRS)
        available_sub_activities = [SubActivityTypeFilterOption(value=r[0], count=r[1]) for r in sub_activity_rows]
        # Count total for pagination
        count_query = select(func.count()).select_from(query.subquery())
        total_count = (await db.execute(count_query)).scalar_one()

        # Apply sorting
        skip = (page - 1) * per_page
        if sort_by and hasattr(InstallDRS, sort_by):
            sort_column = getattr(InstallDRS, sort_by)
            if order == SortOrder.ASC:
                query = query.order_by(asc(sort_column))
            else:
                query = query.order_by(desc(sort_column))
        else:
            query = query.order_by(desc(InstallDRS.installation_date))

        # Apply pagination
        query = query.offset(skip).limit(per_page)

        # Execute
        result = await db.execute(query)
        items = result.unique().scalars().all()

        # Load additional data for each item
        for item in items:
            try:
                history = await comment_service.get_for_owner(db, owner_type="install_drs", owner_id=item.id)
                item.comments = []  # List view efficiency - don't include full history
                item.last_remark = history[-1].text if history else None
                # Load documents
                await service._load_documents(db, item)
            except Exception as e:
                logger.error(f"Error loading data for install_drs {item.id}: {str(e)}", exc_info=True)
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
                options=[ActivityTypeFilterOption(value="Install DRS", count=total_count)]
            ),
            asset_type=AssetTypeFilterCategory(),
            sub_activity_type=SubActivityTypeFilterCategory(
                selected=sub_activity_type or [],
                options=available_sub_activities
            ),
            created_by=UserFilterCategory()
        )
        return response
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in list_install_drs_activities: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


# 2. CREATE / UPDATE (Smart Workflow)
@router.post("/site/{site_id}", response_model=schemas.InstallDRSOut)
async def save_or_submit_activity(
    site_id: int,
    payload: schemas.InstallDRSUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_submit_activity)
):
    """
    Requirement: Create / Update.
    Logic: If record exists for sub_type, it updates; otherwise, it creates.
    """
    try:
        return await service.create_or_update_activity(
            db, site_id=site_id, obj_in=payload, actor_id=current_user.id
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in save_or_submit_activity: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

# 3. GET DETAILS BY ID
@router.get("/{pk_id}", response_model=schemas.InstallDRSOut)
async def get_activity_details_by_id(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """
    Requirement: Get details by ID.
    Includes the full Remark History (Comments).
    """
    try:
        obj = await service.get_with_history(db, pk_id=pk_id)
        if not obj:
            raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Activity record not found")
        return obj
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_activity_details_by_id {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

# 4. DELETE
@router.delete("/{pk_id}", status_code=http_status.HTTP_200_OK)
async def delete_activity(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_submit_activity)
):
    """
    Performs a SOFT delete on a 'Saved as draft' record and returns a confirmation message.
    """
    try:
        logger.info(f"ROUTER: User {current_user.email} attempting to delete record ID {pk_id}")

        db_obj = await service.get(db, pk_id=pk_id)
        if not db_obj:
            raise HTTPException(http_status.HTTP_404_NOT_FOUND, detail="Activity record not found")

        if db_obj.status_id != 3:
            logger.warning(f"DELETE BLOCKED: Record ID {pk_id} is not a draft (Status: {db_obj.status_id})")
            raise HTTPException(
                status_code=http_status.HTTP_400_BAD_REQUEST,
                detail="Only records in 'Saved as draft' status can be deleted."
            )

        # Perform the cascading soft deletes
        await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
        comments = await comment_service.get_for_owner(db, owner_type="install_drs", owner_id=pk_id)
        for comment in comments:
            await comment_service.delete(db, pk_id=comment.id, actor_id=current_user.id)

        await db.commit()
        logger.info(f"DELETE SUCCESS: Draft record ID {pk_id} soft-deleted.")

        # --- THE FIX: Return a clear message ---
        return {"message": f"Draft record for '{db_obj.sub_activity_type}' successfully deleted."}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_activity {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

    # Perform the cascading soft deletes
    await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
    comments = await comment_service.get_for_owner(db, owner_type="install_drs", owner_id=pk_id)
    for comment in comments:
        await comment_service.delete(db, pk_id=comment.id, actor_id=current_user.id)

    await db.commit()
    logger.info(f"DELETE SUCCESS: Draft record ID {pk_id} soft-deleted.")

    return {"message": f"Draft record for '{db_obj.sub_activity_type}' successfully deleted."}


@router.get("/site/{site_id}", response_model=List[schemas.InstallDRSOut])
async def list_activities_for_site_dashboard(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """Helper: Returns the 3 rows (Civil, Earthing, DRS) for the Figma Table."""
    try:
        return await service.list_activities(db, site_id=site_id)
    except Exception as e:
        logger.error(f"Unexpected error in list_activities_for_site_dashboard: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.get("/site/{site_id}/type/{sub_type}", response_model=schemas.InstallDRSOut)
async def get_specific_sub_activity(
    site_id: int,
    sub_type: InstallDRSSubActivity,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """Helper: Loads the specific form data for 'Civil work' etc."""
    try:
        obj = await service.get_by_site_and_type(db, site_id=site_id, sub_type=sub_type)
        if not obj:
            raise HTTPException(http_status.HTTP_204_NO_CONTENT)
        return await service.get_with_history(db, pk_id=obj.id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_specific_sub_activity: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

