from __future__ import annotations
import logging
from typing import List, Optional
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status as http_status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select, or_, func, Integer, cast
from starlette import status

from app.core.database import get_db
from app.core.pagination import create_paginated_response
from app.modules.common.base_schemas import PaginatedResponse, AssetTypeFilterCategory, UserFilterCategory, Filters, \
    AssetTypeFilterOption, StatusFilterOption, SiteStatusFilterCategory, SiteStatusFilterOption
from app.modules.common.base_service import SortOrder, get_available_statuses_with_counts,get_available_asset_types_with_counts 
from app.core.enums import UserRole, SitePermissions
from app.modules.users.models import User
from .schemas import SteelActivityDashboardOut
from ..auth.service import require_permission, get_current_active_user
from . import schemas
from .service import service
# from ..projects.router import can_assign_tpi
from app.modules.activities.service import service as activity_service
logger = logging.getLogger(__name__)
router = APIRouter()

# need
can_manage_sites = require_permission(SitePermissions.CREATE)
is_authenticated = get_current_active_user
can_create_site = require_permission(SitePermissions.CREATE)
# For now, we can assume that if you can create, you can also update a draft.
can_update_site = require_permission(SitePermissions.CREATE)
can_assign_tpi = require_permission(SitePermissions.ASSIGN_TPI)

is_authenticated = get_current_active_user

@router.get("/dashboard-list", response_model=List[schemas.SiteDashboardRow])
async def get_dashboard_list(
        skip: int = 0,
        limit: int = 100,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    try:
        return await service.get_dashboard_list(db, skip=skip, limit=limit)
    except Exception as e:
        logger.error(f"Unexpected error in get_dashboard_list: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.post("/", response_model=schemas.SiteOut, status_code=http_status.HTTP_201_CREATED)
async def create_site(
        payload: schemas.SiteCreate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_create_site)
):
    try:
        return await service.create_site(db, obj_in=payload, actor=current_user)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(http_status.HTTP_409_CONFLICT, "A site with this unique ID already exists.")
    except Exception as e:
        logger.error(f"Failed to create site: {e}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to create site: {str(e)}"
        )


@router.get("", response_model=PaginatedResponse[schemas.SiteOut])
async def list_all_sites(
        db: AsyncSession = Depends(get_db),
        project_id: Optional[int] = Query(None, description="Filter by project ID"),
        geo_area_id: Optional[int] = Query(None, description="Filter by geographical area ID"),
        status_id: Optional[int] = Query(None, description="Filter by activity status ID"),
        search: Optional[str] = Query(None, description="Search by site name or site ID"),
        sort_by: Optional[str] = Query("id",
                                       description="Field to sort by (id, site_name, start_date, target_date, created_date)"),
        order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
        page: int = Query(1, ge=1, description="Page number (1-indexed)"),
        per_page: int = Query(50, ge=1, le=1000, description="Items per page"),
        asset_type: Optional[str] = Query(None, description="Filter by asset type name"),
        status_name: Optional[str] = Query(None, description="Filter by activity status name"),
        project_search: Optional[str] = Query(None, description="Search by project ID or name"),
        start_date: Optional[date] = Query(None, description="Filter sites starting on or after this date"),
        end_date: Optional[date] = Query(None, description="Filter sites with target date on or before this date"),
        site_status_name: Optional[str] = Query(None, description="Filter by site status name"),
        current_user: User = Depends(is_authenticated)
):
    """
    Retrieves a paginated list of sites with comprehensive filtering, sorting, and search.

    Query Parameters:
        - project_id: Filter by project ID
        - geo_area_id: Filter by geographical area ID
        - status_id: Filter by activity status ID
        - search: Search by site name or site ID (case-insensitive)
        - sort_by: Field to sort by (default: id)
        - order: Sort order - asc or desc (default: desc)
        - page: Page number (1-indexed)
        - per_page: Items per page (max 1000)

    Returns:
        - items: List of sites for the current page
        - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
    """
    try:
        # Build base foundation (common to all cascading filters)
        base_query = select(service.model).where(service.model.is_deleted == 0)
        if project_id:
            base_query = base_query.where(service.model.project_id == project_id)
        if geo_area_id:
            base_query = base_query.where(service.model.geo_area_id == geo_area_id)
        if search:
            base_query = base_query.where(or_(
                service.model.site_name.ilike(f"%{search}%"),
                service.model.site_id.ilike(f"%{search}%")
            ))
            
        from app.modules.projects.models import Project
        from app.modules.assets.models import Asset
        from app.modules.status.models import Status

        if project_search:
            project_search_subq = (
                select(Project.id)
                .where(or_(
                    Project.project_id.ilike(f"%{project_search}%"),
                    Project.project_name.ilike(f"%{project_search}%")
                ))
            )
            base_query = base_query.where(service.model.project_id.in_(project_search_subq))
            
        if start_date:
            base_query = base_query.where(service.model.start_date >= start_date)
        if end_date:
            base_query = base_query.where(service.model.target_date <= end_date)

        from app.modules.projects.models import Project
        from app.modules.assets.models import Asset
        from app.modules.status.models import Status

        # Resolve status_name to ID if provided (for 'selected' in filters)
        resolved_status_id = status_id
        if status_name and not resolved_status_id:
            status_stmt = select(Status.id).where(Status.status_name.ilike(status_name))
            resolved_status_id = (await db.execute(status_stmt)).scalar_one_or_none()
            
        resolved_site_status_id = None
        if site_status_name:
            site_status_stmt = select(Status.id).where(Status.status_name.ilike(site_status_name))
            resolved_site_status_id = (await db.execute(site_status_stmt)).scalar_one_or_none()

        # Query for statuses: Include asset_type and site_status filters but NOT status filter (Ignore-Self)
        status_avail_query = base_query
        if asset_type:
            status_avail_query = status_avail_query.join(Project, Project.id == service.model.project_id) \
                .join(Asset, Asset.id == Project.asset_id) \
                .where(Asset.asset_name.ilike(f"%{asset_type}%"))
        
        if resolved_site_status_id:
            status_avail_query = status_avail_query.where(service.model.status_id == resolved_site_status_id)
        elif site_status_name:
            status_avail_query = status_avail_query.join(Status, Status.id == service.model.status_id) \
                .where(Status.status_name.ilike(site_status_name))
        
        status_rows = await get_available_statuses_with_counts(db, status_avail_query, service.model)
        available_statuses = [StatusFilterOption(id=r[0], status_name=r[1], count=r[2]) for r in status_rows]

        # Query for site_statuses: Include asset_type and activity_status filters but NOT site_status filter (Ignore-Self)
        # We reuse the get_available_statuses_with_counts since they both reference the Status table via model.status_id.
        site_status_avail_query = base_query
        if asset_type:
            site_status_avail_query = site_status_avail_query.join(Project, Project.id == service.model.project_id) \
                .join(Asset, Asset.id == Project.asset_id) \
                .where(Asset.asset_name.ilike(f"%{asset_type}%"))
                
        if resolved_status_id:
            site_status_avail_query = site_status_avail_query.where(service.model.status_id == resolved_status_id)
        elif status_name:
            site_status_avail_query = site_status_avail_query.join(Status, Status.id == service.model.status_id) \
                .where(Status.status_name.ilike(status_name))
                
        site_status_rows = await get_available_statuses_with_counts(db, site_status_avail_query, service.model)
        available_site_statuses = [SiteStatusFilterOption(id=r[0], status_name=r[1], count=r[2]) for r in site_status_rows]

        # Query for asset types: Include status and site_status filters but NOT asset filter (Ignore-Self)
        asset_avail_query = base_query
        if resolved_status_id:
            asset_avail_query = asset_avail_query.where(service.model.status_id == resolved_status_id)
        elif status_name: # Fallback if ID resolution failed for some reason
            asset_avail_query = asset_avail_query.join(Status, Status.id == service.model.status_id) \
                .where(Status.status_name.ilike(status_name))
                
        if resolved_site_status_id:
            # We must correctly join if hasn't been joined
            asset_avail_query = asset_avail_query.where(service.model.status_id == resolved_site_status_id)
        elif site_status_name:
            # Avoid join conflict if already joined for status_name
            if not status_name:
                asset_avail_query = asset_avail_query.join(Status, Status.id == service.model.status_id) \
                    .where(Status.status_name.ilike(site_status_name))
            else:
                asset_avail_query = asset_avail_query.where(Status.status_name.ilike(site_status_name))
        
        asset_avail_query = asset_avail_query.join(Project, Project.id == service.model.project_id)
        asset_rows = await get_available_asset_types_with_counts(db, asset_avail_query, Project)
        available_assets = [AssetTypeFilterOption(value=r[0], count=r[1]) for r in asset_rows]

        # Final Query for data: Include BOTH filters
        query = status_avail_query # Already has asset_type filter (and site_status natively)
        if resolved_status_id:
            query = query.where(service.model.status_id == resolved_status_id)
        elif status_name:
            query = query.join(Status, Status.id == service.model.status_id) \
                .where(Status.status_name.ilike(status_name))
                
        # (It already has resolved_site_status_id logic applied in status_avail_query)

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

        # Standardize result extraction from scalars
        result_items = list(items)
        for item in result_items:
            db.expunge(item)
            service._hydrate_site_response(item)

        # Load comments and last_remark for each item to detect approval
        # await service.hydrate_sites_with_comments(db, result_items)

        # Create the final paginated response with cascading filters
        response = create_paginated_response(result_items, total_count, page, per_page)
        from app.modules.common.base_schemas import StatusFilterCategory
        response.filters = Filters(
            activity_status=StatusFilterCategory(
                selected=[resolved_status_id] if resolved_status_id else [],
                options=available_statuses
            ),
            site_status=SiteStatusFilterCategory(
                selected=[resolved_site_status_id] if resolved_site_status_id else [],
                options=available_site_statuses
            ),
            asset_type=AssetTypeFilterCategory(
                selected=[asset_type] if asset_type else [],
                options=available_assets
            ),
            created_by=UserFilterCategory()
        )
        return response
    except Exception as e:
        logger.error(f"Unexpected error in list_all_sites: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )
@router.get("/project/{project_id}", response_model=PaginatedResponse[schemas.SiteOut])
async def list_sites_by_project(
    project_id: int,
    db: AsyncSession = Depends(get_db),
    search: Optional[str] = Query(None, description="Search by site name or site ID"),
    sort_by: Optional[str] = Query("id", description="Field to sort by"),
    order: SortOrder = Query(SortOrder.DESC, description="Sort order"),
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(10, ge=1, le=1000, description="Items per page"),
    geo_area_ids: Optional[str] = Query(None, description="Comma-separated geo area IDs (e.g., '5,6')"),
    activities: Optional[str] = Query(None, description="Comma-separated activity names (e.g., 'Civil Foundation,Steel Installation')"),
    activity_status: Optional[str] = Query(None, description="Comma-separated activity statuses (e.g., 'In Progress,Completed')"),
    current_user: User = Depends(is_authenticated)
):
    """
    Get all sites for a specific project with advanced filtering and pagination.

    Query Parameters:
        - search: Search by site name or site ID
        - sort_by: Field to sort by (id, site_name, start_date, target_date, created_date)
        - order: Sort order (asc or desc)
        - page: Page number (1-indexed)
        - per_page: Items per page (max 1000)
        - geo_area_ids: Comma-separated geo area IDs (e.g., '5,6')
        - activities: Comma-separated activity names
        - activity_status: Comma-separated activity statuses

    Returns:
        - items: List of sites for the current page
        - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
    """
    logger.info(f"USER {current_user.email} fetching sites for Project ID {project_id}")
    try:
        # Build base query
        query = select(service.model).where(
            (service.model.is_deleted == 0) & (service.model.project_id == project_id)
        )

        # Multi-filter: Comma-separated geo area IDs
        if geo_area_ids:
            try:
                geo_ids = [int(x.strip()) for x in geo_area_ids.split(",") if x.strip().isdigit()]
                if geo_ids:
                    query = query.where(service.model.geo_area_id.in_(geo_ids))
            except (ValueError, AttributeError):
                logger.warning(f"Invalid geo_area_ids format: {geo_area_ids}")

        # Search by site name or site ID
        if search:
            query = query.where(or_(
                service.model.site_name.ilike(f"%{search}%"),
                service.model.site_id.ilike(f"%{search}%")
            ))

        # Count total filtered sites (for pagination)
        try:
            subquery = query.subquery()
            count_query = select(func.count(func.distinct(subquery.c.id)))
            total_count = await db.scalar(count_query)
        except Exception as e:
            logger.error(f"Error counting sites: {str(e)}")
            await db.rollback()
            raise HTTPException(
                status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Failed to count sites: {str(e)}"
            )

        # Apply pagination and sorting
        skip = (page - 1) * per_page
        items_query = service._apply_eager_loading(query)
        items_query = service._apply_sorting(items_query, sort_by, order)
        items_query = items_query.offset(skip).limit(per_page)

        result = await db.execute(items_query)
        items = []
        for item in result.unique().scalars().all():
            if item is not None:
                db.expunge(item)
                service._hydrate_site_response(item)
                items.append(item)

        # Calculate current_activity and activity_status for each site
        for item in items:
            # Set default activity values
            item.current_activity = "Site Construction"
            item.activity_status = "In Progress"

        # Load comments and last_remark for each item to detect approval
        # await service.hydrate_sites_with_comments(db, items)

        # Apply activity name filter on in-memory objects (after fetching)
        if activities:
            try:
                activity_list = [x.strip().lower() for x in activities.split(",") if x.strip()]
                if activity_list:
                    filtered_items = []
                    for item in items:
                        current_activity_normalized = item.current_activity.lower() if item.current_activity else ""
                        # Check if any of the requested activities match
                        if any(activity in current_activity_normalized or current_activity_normalized in activity 
                               for activity in activity_list):
                            filtered_items.append(item)
                    items = filtered_items
                    # Update total count based on filtered items
                    total_count = len(items)
            except Exception as e:
                logger.warning(f"Error applying activity filter to items: {str(e)}")
                # Continue with unfiltered items if there's an error

        # Apply activity status filter on in-memory objects (after fetching)
        if activity_status:
            try:
                status_list = [x.strip().lower() for x in activity_status.split(",") if x.strip()]
                if status_list:
                    filtered_items = []
                    for item in items:
                        site_activity_status_normalized = item.activity_status.lower() if item.activity_status else ""
                        # Check if any of the requested statuses match
                        if any(status in site_activity_status_normalized or site_activity_status_normalized in status 
                               for status in status_list):
                            filtered_items.append(item)
                    items = filtered_items
                    # Update total count based on filtered items
                    total_count = len(items)
            except Exception as e:
                logger.warning(f"Error applying activity status filter to items: {str(e)}")
                # Continue with unfiltered items if there's an error

        return create_paginated_response(items, total_count, page, per_page)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in list_sites_by_project for project {project_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.get("/{pk_id}", response_model=schemas.SiteOut)
async def get_site_detail(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    try:
        db_obj = await service.get_with_history(db, pk_id=pk_id)


        if not db_obj:
            raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Site not found")
        return db_obj
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_site_detail {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.patch("/{pk_id}/assign-supervisor", response_model=schemas.SiteOut)
async def assign_site_supervisor(
    pk_id: int,
    payload: schemas.AssignSupervisorRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_update_site)
):
    try:
        return await service.assign_personnel(
            db, site_id=pk_id, profile_id=payload.supervisor_id, role=UserRole.SUPERVISOR, actor_id=current_user.id
        )
    except ValueError as e:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, str(e))


@router.patch("/{pk_id}/assign-tpi", response_model=schemas.SiteOut)
async def assign_site_tpi(
        pk_id: int,
        payload: schemas.AssignTpiRequest,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_assign_tpi)
):
    try:
        return await service.assign_personnel(
            db,
            site_id=pk_id,

            profile_id=payload.tpi_engineer_id,
            role=UserRole.TPI_ENGINEER,
            actor_id=current_user.id
        )
    except ValueError as e:
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, str(e))

@router.post("/{pk_id}/submit-documents", response_model=schemas.SiteOut)
async def submit_site_documents(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(can_manage_sites)
):
    """
    Standard Action API: Validates all pre-construction requirements
    and hands the site over to the TPI.
    """
    logger.info(f"ACTION: User {current_user.email} is submitting documents for Site {pk_id}")
    return await service.submit_pre_construction_documents(db, pk_id=pk_id, actor_id=current_user.id)

@router.delete("/{pk_id}/unassign-supervisor/{user_id}", response_model=schemas.SiteOut)
async def unassign_site_supervisor(
        pk_id: int,
        user_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_manage_sites)
):
    try:
        return await service.unassign_personnel(
            db, site_id=pk_id, user_id=user_id, role=UserRole.SUPERVISOR, actor_id=current_user.id
        )
    except Exception as e:
        logger.error(f"Unexpected error in unassign_site_supervisor for site {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.delete("/{pk_id}/unassign-tpi/{user_id}", response_model=schemas.SiteOut)
async def unassign_site_tpi(
        pk_id: int,
        user_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_manage_sites)
):
    try:
        return await service.unassign_personnel(
            db, site_id=pk_id, user_id=user_id, role=UserRole.TPI_ENGINEER, actor_id=current_user.id
        )
    except Exception as e:
        logger.error(f"Unexpected error in unassign_site_tpi for site {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )
# @router.get("/{pk_id}/display", response_model=schemas.SiteDisplayOut)
# async def get_site_for_display(
#     pk_id: int,
#     db: AsyncSession = Depends(get_db),
#     current_user: User = Depends(is_authenticated)
# ):
#     """
#     Retrieves site data formatted as a list of Label-Value pairs for UI display.
#     """
#     display_data = await service.get_site_for_display(db, pk_id=pk_id)
#     if not display_data:
#         raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Site not found")
#     return display_data

@router.get("/{pk_id}/display", response_model=schemas.SiteDisplayOut)
async def get_site_for_display(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """
    Retrieves site data and trenchless authorization status for the UI.
    """
    # 1. Get the standard display data (Label-Value pairs)
    display_data = await service.get_site_for_display(db, pk_id=pk_id)

    if not display_data:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Site not found")

    # 2. CALL YOUR EXISTING ACTIVITY LOGIC
    # We check if there are any approved feasibility profiles (Status 24)
    approved_profiles = await activity_service.get_approved_trenchless_profiles(db, pk_id)

    # 3. SET THE VARIABLE FOR THE FRONTEND
    # If the list has data, it means TPI has approved a profile
    display_data.is_trenchless_authorized = len(approved_profiles) > 0

    return display_data
@router.patch("/{pk_id}", response_model=schemas.SiteOut)
async def update_site(
        pk_id: int,
        payload: schemas.SiteUpdate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_update_site)
):
    """
    Updates an existing site. Used for saving drafts or resubmitting for rework.
    """
    db_obj = await service.get(db, pk_id=pk_id)
    if not db_obj:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Site not found")

    # Add any additional ownership/role checks here if needed

    return await service.update_site(db, db_obj=db_obj, obj_in=payload, actor=current_user)


@router.delete("/{pk_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_site(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """
    Soft deletes a site ONLY if it is in Draft status (status_id = 3).
    Sets is_deleted = 1 and is_active = 0.
    Only the user who created the site can delete it.
    """
    # Verify the site exists
    site = await service.get(db, pk_id=pk_id)
    if not site:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Site not found")

    # If caller is the creator, allow deletion; otherwise enforce permission
    if site.created_by != current_user.id:
        # Enforce 'site:create' permission for non-owners
        permission_checker = require_permission(SitePermissions.CREATE)
        try:
            await permission_checker(current_user=current_user)
        except HTTPException:
            raise

    try:
        await service.delete_draft_site(db, pk_id=pk_id, actor_id=current_user.id)
        logger.info(f"SITE_DELETE_SUCCESS: User {current_user.email} soft-deleted site ID {pk_id}")
    except Exception as e:
        await db.rollback()
        logger.error(f"SITE_DELETE_FAILURE: {str(e)}")
        raise HTTPException(
            http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to delete site: {str(e)}"
        )

    return None


@router.get("/{pk_id}/steel-activity-dashboard", response_model=SteelActivityDashboardOut)
async def get_steel_activity_dashboard(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """
    Retrieves the dynamic activity dashboard and calculates chainage-segment-based overall progress.
    """
    try:
        return await service.get_activity_dashboard(db, pk_id=pk_id)
    except ValueError as e:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, str(e))