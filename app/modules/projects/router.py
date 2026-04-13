
from __future__ import annotations
import logging
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from typing import List, Optional, Union

from fastapi import Query, APIRouter, Depends, HTTPException, status as http_status, Request
from sqlalchemy import select, or_, func, Integer, cast, case
from sqlalchemy.orm import joinedload

from app.core.database import get_db
from app.core.pagination import create_paginated_response
from app.core.filters import (
    ProjectFilterParams,
    apply_filters,
    compute_dashboard_counts,
    build_project_base_query,
    build_project_filters,
)


from app.modules.common.base_service import (
    SortOrder, 
    get_available_statuses_with_counts,
    get_available_asset_types_with_counts,
    get_available_creators_with_counts
)

from app.core.enums import ProjectPermissions, UserRole
from app.modules.users.models import User
from app.modules.contractors.models import Contractor
from app.modules.tpi_engineers.models import TpiEngineer
from app.modules.supervisor.models import Supervisor
from app.modules.assets.models import Asset
from . import schemas
from .validators import (
    validate_contractor_assignment_rules,
    validate_create_peso_requirements,
    validate_create_submission_requirements,
    validate_tpi_assignment_rules,
    validate_update_peso_requirements,
    validate_update_submission_requirements,
)

from app.modules.projects.models import Project
from app.modules.comments.service import service as comment_service
from app.modules.common.comment_helper import populate_comment_fields

from .service import service

from ..auth.service import require_permission, get_current_active_user
from ..geoarea.models import GeographicalArea
from ..status.models import Status
from app.modules.activities.models import SiteActivity
from app.modules.sites.models import Site

logger = logging.getLogger(__name__)
router = APIRouter()

# --- Permission Dependencies for this Module ---
can_create_project = require_permission(ProjectPermissions.CREATE)
can_assign_contractor = require_permission(ProjectPermissions.ASSIGN_CONTRACTOR)
can_assign_tpi = require_permission(ProjectPermissions.ASSIGN_TPI)
can_assign_supervisor = require_permission(ProjectPermissions.ASSIGN_SUPERVISOR)

async def _attach_equipment_site_activities(db: AsyncSession, projects: list[Project]) -> None:
    """
    Attach JSON-based equipment activities to the primary site on each project without
    relying on ORM relationships.
    Creates transient attribute: site.equipment_activities = [ {...}, ... ]
    """
    site_ids: list[int] = []
    primary_site_by_id: dict[int, Site] = {}

    for p in projects or []:
        if not getattr(p, "sites", None):
            continue
        s = p.sites[0]
        if not s or getattr(s, "is_deleted", 0):
            continue
        site_ids.append(s.id)
        primary_site_by_id[s.id] = s

    if not site_ids:
        return

    stmt = (
        select(SiteActivity)
        .options(joinedload(SiteActivity.status))
        .where(
            SiteActivity.site_id.in_(site_ids),
            SiteActivity.is_deleted == 0,
            SiteActivity.master_activity_id == 17,  # Create Equipment
        )
        .order_by(SiteActivity.id.desc())
    )
    res = await db.execute(stmt)

    grouped: dict[int, list[dict]] = {}
    for sa in res.scalars().all():
        grouped.setdefault(sa.site_id, []).append(
            {
                "id": sa.id,
                "status_id": sa.status_id,
                "status_name": sa.status.status_name if getattr(sa, "status", None) else None,
                "record_date": sa.record_date.isoformat() if sa.record_date else None,
                "activity_details": sa.activity_details or {},
                "activity_attachments": sa.activity_attachments or {},
            }
        )

    for sid, site_obj in primary_site_by_id.items():
        setattr(site_obj, "equipment_activities", grouped.get(sid, []))


@router.get("/dashboard-summary", response_model=schemas.ProjectDashboardResponse)
async def get_dashboard_summary(
        asset_id: int | None = None,
        db: AsyncSession = Depends(get_db),
        user: User = Depends(get_current_active_user),
):
    """
    [DEPRECATED] Use GET / instead.
    Returns only dashboard summary without projects list.
    """
    return await service.get_dashboard_data(db=db, user=user, asset_id=asset_id)


# async def _validate_pincode(db: AsyncSession, pincode: str | None, geo_area_id: int | None) -> None:
#     """
#     Validates that the given pincode exists in ISUAreaMapping and, when
#     geo_area_id is provided, belongs to that Geographical Area.
#     Raises HTTP 400 if the pincode is not found or does not match the area.
#     """
#     if not pincode:
#         return

#     from app.modules.geoarea.models import ISUAreaMapping, GeographicalArea as GeoAreaModel

#     if geo_area_id:
#         # Resolve ga_area_code from the geo_area_id, then match directly in ISUAreaMapping
#         geo_area = await db.get(GeoAreaModel, geo_area_id)
#         if not geo_area:
#             raise HTTPException(
#                 status_code=http_status.HTTP_400_BAD_REQUEST,
#                 detail=f"Geographical area ID {geo_area_id} not found."
#             )

#         exists = await db.scalar(
#             select(ISUAreaMapping.id).where(
#                 func.trim(ISUAreaMapping.ga_area_code) == str(geo_area.ga_area_code).strip(),
#                 func.trim(ISUAreaMapping.pincode) == str(pincode).strip(),
#             )
#         )
#         if not exists:
#             raise HTTPException(
#                 status_code=http_status.HTTP_400_BAD_REQUEST,
#                 detail=f"Pincode '{pincode}' is not registered under the selected Geographical Area.",
#             )
#     else:
#         exists = await db.scalar(
#             select(ISUAreaMapping.id).where(
#                 func.trim(ISUAreaMapping.pincode) == str(pincode).strip()
#             )
#         )
#         if not exists:
#             raise HTTPException(
#                 status_code=http_status.HTTP_400_BAD_REQUEST,
#                 detail=f"Pincode '{pincode}' does not exist in the system.",
#             )


@router.post("/", response_model=schemas.ProjectWithSites, status_code=http_status.HTTP_201_CREATED)
async def create_project(
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_create_project),
):
    """
    Creates a new Project record with flexible data handling.
    
    Supports both:
    1. JSON request body (application/json) - cleaner for API clients
    2. Multipart form data (multipart/form-data) - for file uploads with dynamic grouping
    
    The endpoint auto-detects the content-type and handles accordingly.
    
    JSON Body Example:
    {
        "project_name": "My Project",
        "asset_id": 1,
        "geo_area_id": 5,
        "is_final_submit": false,
        "contractor_id": 2
    }
    
    Multipart Form Example:
    - project_name=My Project
    - asset_id=1
    - geo_area_id=5
    - project_files[review][0]=@drawing.pdf
    - project_files[inspection][0]=@report.pdf
    - peso_file=@peso.pdf
    
    Returns:
        ProjectWithSites with all related data
    """
    try:
        payload, files_by_label, is_multipart = await service.parse_create_request(request)
        asset = await db.get(Asset, payload.asset_id)
        if not asset:
            raise HTTPException(http_status.HTTP_400_BAD_REQUEST, "Invalid asset selected.")
        peso_history_before = service._snapshot_peso_history(None)

        await validate_create_submission_requirements(
            db=db,
            payload=payload,
            files_by_label=files_by_label,
            asset_name=asset.asset_name,
        )
        validate_create_peso_requirements(payload=payload, files_by_label=files_by_label)

        logger.info(
            f"PROJECT_POST: User {current_user.email} creating project '{payload.project_name}' "
            f"(mode={'multipart' if is_multipart else 'json'})."
        )

        # The service handles ID generation, draft status, and auto-site creation
        # await _validate_pincode(db, pincode, geo_area_id)
        new_project = await service.create_project(db, obj_in=payload, actor_id=current_user.id)

        logger.info(f"PROJECT_POST_SUCCESS: Created ID {new_project.id} with status {new_project.status_id}")

        await service.upload_project_files(
            db,
            project_id=new_project.id,
            project_id_str=str(new_project.project_id),
            files_by_label=files_by_label,
            actor_id=current_user.id,
            operation="created",
            peso_history_before=peso_history_before,
        )

        created_project = await service.get_project_with_status(db, pk_id=new_project.id)
        return _attach_project_editable_flag(created_project, current_user)

    except IntegrityError as e:
        await db.rollback()
        # Retrieve the raw error from the database driver (asyncpg)
        # This will look like: "Key (project_id)=(GAS-None-STEEL-001) already exists."
        raw_error = str(e.orig) if hasattr(e, 'orig') else str(e)

        logger.error(f"PROJECT_POST_CONFLICT: {raw_error}")

        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail=f"Database Conflict: {raw_error}"
        )
    except ValueError as e:
        logger.warning(f"PROJECT_POST_VAL_ERROR: {str(e)}")
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=str(e)
        )
@router.get("/", response_model=schemas.ProjectPaginatedResponse)
async def list_projects(
    asset_type: Optional[List[str]] = Query(None, description="Filter by Asset Type name. Repeat param for multiple (e.g., '?asset_type=DRS&asset_type=Steel')"),
    geo_area: Optional[str] = Query(None, description="Filter by Geo Area ID, Name, or Code"),
    status_filter: Optional[List[str]] = Query(None, description="Filter by Status ID or Name. Repeat param for multiple (e.g., '?status_filter=In Progress&status_filter=Completed')"),
    search: Optional[str] = Query(None, description="Search by Project Name, Project ID, or Area Name"),
    status_ids: Optional[List[str]] = Query(None, description="Filter by status IDs. Repeat param for multiple (e.g., '?status_ids=1&status_ids=8')"),
    geo_area_ids: Optional[List[str]] = Query(None, description="Filter by geo area IDs. Repeat param for multiple (e.g., '?geo_area_ids=5&geo_area_ids=6')"),
    creator_ids: Optional[List[str]] = Query(None, description="Filter by creator/BPCL Engineer user IDs. Repeat param for multiple (e.g., '?creator_ids=101&creator_ids=105')"),
    updater_ids: Optional[List[str]] = Query(None, description="Filter by updater user IDs. Repeat param for multiple (e.g., '?updater_ids=201&updater_ids=202')"),
    supervisor_ids: Optional[List[str]] = Query(None, description="Filter by supervisor IDs. Repeat param for multiple (e.g., '?supervisor_ids=301&supervisor_ids=305')"),
    contractor_ids: Optional[List[str]] = Query(None, description="Filter by contractor IDs. Repeat param for multiple (e.g., '?contractor_ids=401&contractor_ids=402')"),
    tpi_engineer_ids: Optional[List[str]] = Query(None, description="Filter by TPI Engineer IDs. Repeat param for multiple (e.g., '?tpi_engineer_ids=501&tpi_engineer_ids=502')"),
    assigned_by: Optional[List[str]] = Query(None, description="Unified filter by assigner IDs. For contractor/TPI: BPCL engineer; for supervisor: contractor. (e.g., '?assigned_by=1&assigned_by=18')"),
    activities: Optional[List[str]] = Query(None, description="Filter by activity names. Repeat param for multiple (e.g., '?activities=Install+DRS&activities=Create+Equipment')"),
    activity_status: Optional[List[str]] = Query(None, description="Filter by activity statuses. Repeat param for multiple (e.g., '?activity_status=In+Progress&activity_status=Pending')"),
    start_date: Optional[date] = Query(None, description="Filter projects starting on or after this date"),
    end_date: Optional[date] = Query(None, description="Filter projects with target date on or before this date"),
    sort_by: Optional[str] = Query("id", description="Field to sort by"),
    order: SortOrder = Query(SortOrder.DESC, description="Sort order"),
    page: int = Query(1, ge=1, description="Page number"),
    per_page: int = Query(50, ge=1, le=200, description="Items per page"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """
    Retrieves a paginated list of projects with advanced filtering and status counts.
    
    Returns:
        - items: List of projects for the current page
        - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
        - project_status_count: Counts for pending, in-progress, and complete projects (reflects applied filters)
    """
    try:
        # Build filter params object — passed to all filter helpers from app.core.filters
        params = ProjectFilterParams(
            asset_type=asset_type,
            geo_area=geo_area,
            geo_area_ids=geo_area_ids,
            status_filter=status_filter,
            status_ids=status_ids,
            creator_ids=creator_ids,
            updater_ids=updater_ids,
            supervisor_ids=supervisor_ids,
            contractor_ids=contractor_ids,
            tpi_engineer_ids=tpi_engineer_ids,
            activities=activities,
            activity_status=activity_status,
            start_date=start_date,
            end_date=end_date,
            search=search,
            assigned_by=assigned_by,
            # start_date=start_date,
            # end_date=end_date,
            _user_role=current_user.role.value if current_user.role else None,
        )

        # ------------------------------------------------------------------
        # 1. Main Data Fetching & Initial Filtering
        # ------------------------------------------------------------------
        query = build_project_base_query(service.model, params, current_user)

        skip = (page - 1) * per_page
        needs_in_memory_filter = bool(activities or activity_status)
        sql_items_base = []  # Populated by whichever path runs (used for static counts)
        items = []           # Final page-scoped items to return
        total_count = 0      # Total matching count for pagination
        all_filtered_items = []  # All filtered items (pre-pagination)

        if not needs_in_memory_filter:
            # ── Fast path (SQL only) ───────────────────────────────────────
            items_query = service._apply_eager_loading(query)
            items_query = service._apply_sorting(items_query, sort_by, order)
            
            # For strict cascading, we need the FULL filtered list to calculate metadata
            result = await db.execute(items_query)
            all_filtered_items = result.unique().scalars().all()
            await _attach_equipment_site_activities(db, all_filtered_items)
            for item in all_filtered_items:
                db.expunge(item)
                service._hydrate_project_response(item,hydrate_target_date = True)
            
            # apply_filters is imported from app.core.filters — params object already built above

            # Fetch the "Absolute Context Base" — RBAC + search only, all frontend filters ignored
            base_items_query = build_project_base_query(
                service.model, params, current_user,
                ignore_status=True, ignore_asset=True, ignore_creator=True,
                ignore_area=True, ignore_supervisor=True, ignore_contractor=True, ignore_tpi=True
            )
            base_items_query = service._apply_eager_loading(base_items_query)
            base_items_query = service._apply_sorting(base_items_query, sort_by, order)

            result = await db.execute(base_items_query)
            sql_items_base = result.unique().scalars().all()
            await _attach_equipment_site_activities(db, sql_items_base)
            for item in sql_items_base:
                db.expunge(item)
                service._hydrate_project_response(item, hydrate_target_date=True)

            # A. Strict Filtered Items (for Results and Dashboard)
            all_filtered_items = apply_filters(sql_items_base, params)
            total_count = len(all_filtered_items)
            items = all_filtered_items[skip:skip + per_page]

        else:
            # ── Slow path (activities / activity_status active) ────────────
            # apply_filters from app.core.filters handles both fast and slow paths

            # Fetch full unfiltered base (for static counts and metadata)
            base_items_query = build_project_base_query(
                service.model, params, current_user,
                ignore_status=True, ignore_asset=True, ignore_creator=True,
                ignore_area=True, ignore_supervisor=True, ignore_contractor=True, ignore_tpi=True
            )
            base_items_query = service._apply_eager_loading(base_items_query)
            base_items_query = service._apply_sorting(base_items_query, sort_by, order)
            result = await db.execute(base_items_query)
            sql_items_base = result.unique().scalars().all()
            await _attach_equipment_site_activities(db, sql_items_base)
            for item in sql_items_base:
                db.expunge(item)
                service._hydrate_project_response(item, hydrate_target_date=True)

            # Apply all filters (including activities) in memory
            all_filtered_items = apply_filters(sql_items_base, params)
            total_count = len(all_filtered_items)
            items = all_filtered_items[skip:skip + per_page]


        # ── DASHBOARD COUNTS (delegated to app.core.filters) ─────────────────
        pending_count, inprogress_count, completed_count, remaining_count = compute_dashboard_counts(
            sql_items_base, params
        )



        # Load documents and comments only for the current page items — avoids N+1 across all results
        for item in items:
            await service._load_documents(db, item)
            await populate_comment_fields(db, item, owner_type='project', owner_id=item.id)
            service.attach_project_editable_flag(item, current_user)
            
        # ------------------------------------------------------------------
        # 2. Cascading Filter Metadata (persona-based, delegated to filter_metadata.py)
        # ------------------------------------------------------------------
        filters_data = build_project_filters(
            sql_items_base, all_filtered_items, params, current_user
        )

        paginated_response = create_paginated_response(items, total_count, page, per_page)

        total_project_count = pending_count + inprogress_count + completed_count + remaining_count
        net_inprogress_count = inprogress_count + remaining_count + pending_count

        return schemas.ProjectPaginatedResponse(
            items=paginated_response.items,
            pagination=paginated_response.pagination,
            project_status_count=schemas.ProjectStatusCount(
                pending_count=pending_count,
                inprogress_count=inprogress_count,
                net_inprogress_count=net_inprogress_count,
                complete_count=completed_count,
                remaining_count=remaining_count,
                total_project_count=total_project_count
            ),
            filters=filters_data
        )
    except Exception as e:
        logger.error(f"Error fetching projects: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=http_status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to fetch projects: {str(e)}"
        )
    


async def _check_project_access(project, user: User, db: AsyncSession):
    """
    Verifies that the current user has permission to view the project.
    """
    # Draft (status_id=3) is private to its creator — no role can bypass this.
    if project.status_id == 3 and project.created_by != user.id:
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, "Access denied. This project is a draft and only visible to its creator.")

    if user.role in [UserRole.ADMIN, UserRole.TM]:
        return

    if user.role == UserRole.BPCL_ENGINEER:
        # BPCL Engineer can only view validation/projects they created?
        # Or can they view all? LIST says: created_by == user.id.
        if project.created_by != user.id:
             raise HTTPException(http_status.HTTP_403_FORBIDDEN, "Access denied. You can only view projects you created.")

    elif user.role == UserRole.CONTRACTOR:
         stmt = select(Contractor.id).where(Contractor.user_id == user.id)
         c_id = await db.scalar(stmt)
         if not c_id or project.contractor_id != c_id:
              raise HTTPException(http_status.HTTP_403_FORBIDDEN, "Access denied. You are not assigned to this project.")

    elif user.role == UserRole.TPI_ENGINEER:
         stmt = select(TpiEngineer.id).where(TpiEngineer.user_id == user.id)
         t_id = await db.scalar(stmt)
         if not t_id or project.tpi_engineer_id != t_id:
              raise HTTPException(http_status.HTTP_403_FORBIDDEN, "Access denied. You are not assigned to this project.")

    elif user.role == UserRole.SUPERVISOR:
         stmt = select(Supervisor.id).where(Supervisor.user_id == user.id)
         s_id = await db.scalar(stmt)
         if not s_id or project.supervisor_id != s_id:
              raise HTTPException(http_status.HTTP_403_FORBIDDEN, "Access denied. You are not assigned to this project.")


def _attach_project_editable_flag(project, current_user: User):
    return service.attach_project_editable_flag(project, current_user)


@router.get("/summary/{asset_type}/{pk_id}", response_model=schemas.ProjectSummaryOut, response_model_exclude_none=True)
async def get_project_summary_by_type(
    asset_type: str,
    pk_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """
    Retrieves a condensed summary of the first matching project for an asset type,
    or a specific project if pk_id is provided.
    """
    return await service.get_project_summary_by_type(db, asset_type=asset_type, user=current_user, pk_id=pk_id)


@router.get("/{pk_id}", response_model=schemas.ProjectOut)
async def get_project(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """
    Production single project fetch — scales to 10M+ records.
    RBAC at SQL level, 1 indexed query, no N+1.
    """
    logger.info(f"PROJECT_GET_ID: User {current_user.email} fetching project pk_id={pk_id}")

    try:
        project = await service.get_project_with_rbac(db, pk_id=pk_id, project_id=None, user=current_user)

        if not project:
            logger.warning(f"PROJECT_GET_ID_404: User {current_user.email} no access to project {pk_id}")
            raise HTTPException(404, "Project not found or access denied.")

        # Draft isolation — build_project_base_query handles list,
        # but direct pk fetch needs this explicit guard
        if project.status_id == 3 and project.created_by != current_user.id:
            logger.warning(f"PROJECT_GET_ID_DRAFT: User {current_user.email} blocked from draft {pk_id}")
            raise HTTPException(404, "Project not found or access denied.")

        # Comment history — populates last_remark, remarks, tm_remark
        await populate_comment_fields(db, project, owner_type='project', owner_id=project.id)
        await service._load_documents(db, project)
        service._hydrate_project_response(project)

        logger.debug(f"PROJECT_GET_ID_SUCCESS: User {current_user.email} fetched project {pk_id}")
        return _attach_project_editable_flag(project, current_user)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"PROJECT_GET_ID_ERROR: User {current_user.email} project {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(500, detail="Failed to fetch project. Please try again.")

@router.get("/by-project-id/{project_id}", response_model=schemas.ProjectOut)
async def get_project_by_project_id(
        project_id: str,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(get_current_active_user)
):
    """
    Single project by project_id string (GAS-MUM-DRS-001).
    Same production optimizations as get_project.
    """
    logger.info(f"PROJECT_GET_PROJECTID: User {current_user.email} fetching project '{project_id}'")

    try:
        # Single RBAC-aware query using project_id index
        project = await service.get_project_with_rbac(db, project_id=project_id, user=current_user)

        if not project:
            logger.warning(f"PROJECT_GET_PROJECTID_404: User {current_user.email} no access to project '{project_id}'")
            raise HTTPException(404, f"Project '{project_id}' not found or access denied.")

        await service._load_documents(db, project)
        service._hydrate_project_response(project)

        logger.debug(f"PROJECT_GET_PROJECTID_SUCCESS: User {current_user.email} fetched project '{project_id}'")
        return project

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"PROJECT_GET_PROJECTID_ERROR: User {current_user.email} project '{project_id}': {str(e)}",
                     exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Failed to fetch project. Please try again."
        )

@router.get("/{pk_id}/project-display", response_model=schemas.ProjectDisplayResponse)
async def get_project_display(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Return project-display response with nested project/site details and overall site progress."""
    try:
        params = ProjectFilterParams(
            _user_role=current_user.role.value if current_user.role else None
        )
        query = build_project_base_query(service.model, params, current_user)
        query = query.where(service.model.id == pk_id)
        query = service._apply_eager_loading(query)

        result = await db.execute(query)
        project = result.unique().scalar_one_or_none()

        if not project:
            raise HTTPException(404, "Project not found or access denied.")

        if project.status_id == 3 and project.created_by != current_user.id:
            raise HTTPException(404, "Project not found or access denied.")

        # Attach JSON-based equipment activities before building response
        await _attach_equipment_site_activities(db, [project])

        # Ensure peso_document and project_documents are hydrated for display response.
        await service._load_documents(db, project)
        
        # Hydrate project response to populate provisional_extended_target_date
        service._hydrate_project_response(project)

        return service.build_project_display_response(project)

    except HTTPException:
        raise
    except Exception as e:
        logger.error(
            f"Error fetching project display payload for {pk_id}: {str(e)}",
            exc_info=True,
        )
        raise HTTPException(500, detail=str(e))





@router.get("/{pk_id}/edit-history", response_model=schemas.ProjectEditHistoryPaginatedResponse)
async def get_project_edit_history(
        pk_id: int,
    history_type: str = Query("all", pattern="^(all|project|peso|supervisor)$"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=200),
    sort_by: str = Query("date", pattern="^(date|last_updated_by|field_name|id|user_role)$"),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    user_role: Optional[UserRole] = Query(None),
    include_related_assignments: bool = Query(
        True,
        description="When user_role is set, include assignment history rows (Contractor/TPI/Supervisor) from other roles.",
    ),
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(get_current_active_user)
):
    project = await service.get_project_with_status(db, pk_id=pk_id)
    if not project:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Project not found")

    await _check_project_access(project, current_user, db)
    items, total_count = await service.get_edit_history(
        db,
        project_id=pk_id,
        history_type=history_type,
        page=page,
        per_page=per_page,
        sort_by=sort_by,
        sort_order=sort_order,
        user_role=user_role,
        include_related_assignments=include_related_assignments,
    )
    paginated_response = create_paginated_response(items, total_count, page, per_page)
    return schemas.ProjectEditHistoryPaginatedResponse(
        items=paginated_response.items,
        pagination=paginated_response.pagination,
    )


@router.patch("/{pk_id}/assign-contractor", response_model=schemas.ProjectOut)
async def assign_contractor(
        pk_id: int,
        payload: schemas.AssignContractorRequest,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_assign_contractor)
):
    project = await service.get(db, pk_id=pk_id)
    if not project:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Project not found")

    if project.created_by != current_user.id:
        logger.warning(
            f"SECURITY: User '{current_user.email}' attempted to assign contractor to project ID {pk_id}."
        )
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, "Only the creating BPCL Engineer can assign a contractor.")

    logger.info(f"User '{current_user.email}' assigning contractor {payload.contractor_id} to project ID {pk_id}.")

    await validate_contractor_assignment_rules(
        db,
        geo_area_id=project.geo_area_id,
        asset_id=project.asset_id,
        contractor_id=payload.contractor_id,
    )

    # FIX: Removed db.expunge(result) because assign_personnel -> get_project_with_status ALREADY expunged it.
    result = await service.assign_personnel(db, project=project, updates=payload.model_dump(), actor_id=current_user.id)

    return _attach_project_editable_flag(result, current_user)


@router.patch("/{pk_id}/assign-tpi", response_model=schemas.ProjectOut)
async def assign_tpi_engineer(
        pk_id: int,
        payload: schemas.AssignTpiRequest,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_assign_tpi)
):
    project = await service.get(db, pk_id=pk_id)
    if not project:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Project not found")

    if project.created_by != current_user.id:
        logger.warning(
            f"SECURITY: User '{current_user.email}' attempted to assign TPI to project ID {pk_id}."
        )
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, "Only the creating BPCL Engineer can assign a TPI.")

    logger.info(f"User '{current_user.email}' assigning TPI {payload.tpi_engineer_id} to project ID {pk_id}.")

    await validate_tpi_assignment_rules(
        db,
        geo_area_id=project.geo_area_id,
        asset_id=project.asset_id,
        tpi_engineer_id=payload.tpi_engineer_id,
    )

    # FIX: Removed db.expunge(result)
    result = await service.assign_personnel(db, project=project, updates=payload.model_dump(), actor_id=current_user.id)

    return _attach_project_editable_flag(result, current_user)


@router.patch("/{pk_id}/assign-supervisor", response_model=schemas.ProjectOut)
async def assign_supervisor(
        pk_id: int,
        payload: schemas.AssignSupervisorRequest,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_assign_supervisor)
):
    project = await service.get(db, pk_id=pk_id, with_relations=True)
    if not project:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Project not found")

    if not project.contractor:
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, "No contractor is assigned to this project yet.")

    if project.contractor.user_id != current_user.id:
        logger.warning(
            f"SECURITY: User '{current_user.email}' attempted to assign supervisor, but is not the contractor."
        )
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, "You are not the assigned contractor for this project.")

    logger.info(
        f"Contractor '{current_user.email}' assigning supervisor {payload.supervisor_id} to project ID {pk_id}.")

    # FIX: Removed db.expunge(result)
    result = await service.assign_personnel(db, project=project, updates=payload.model_dump(), actor_id=current_user.id)

    return _attach_project_editable_flag(result, current_user)


@router.patch("/{pk_id}", response_model=schemas.ProjectOut)
async def update_project(
        pk_id: int,
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_create_project)
):
    logger.info(f"PROJECT_PATCH: User {current_user.email} updating Project ID {pk_id}")
    db_obj = await service.get(db, pk_id=pk_id)
    if not db_obj:
        raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Project not found")

    if db_obj.created_by != current_user.id:
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, "You do not have permission to edit this project.")

    try:
        peso_history_before = service._snapshot_peso_history(db_obj)
        payload, files_by_label, is_multipart = await service.parse_update_request(request)
        asset = await db.get(Asset, db_obj.asset_id)
        asset_name = asset.asset_name if asset else ""
        await validate_update_submission_requirements(
            db=db,
            db_obj=db_obj,
            payload=payload,
            files_by_label=files_by_label,
            asset_name=asset_name,
        )
        validate_update_peso_requirements(
            db_obj=db_obj,
            payload=payload,
            files_by_label=files_by_label,
        )

        logger.info(f"PROJECT_PATCH: User {current_user.email} updating Project ID {pk_id} (mode={'multipart' if is_multipart else 'json'}).")

        # 1. Apply changes and commit the transaction
        updated_db_obj = await service.update(db, db_obj=db_obj, obj_in=payload, actor_id=current_user.id)

        if not updated_db_obj:
            raise HTTPException(http_status.HTTP_500_INTERNAL_SERVER_ERROR, "Project update failed")

        project_id = updated_db_obj.id
        project_id_str = updated_db_obj.project_id

        logger.info(f"PROJECT_PATCH_SUCCESS: Project ID {pk_id} permanently updated.")

        # 2. Handle file uploads (PESO and project documents)
        await service.upload_project_files(
            db,
            project_id=project_id,
            project_id_str=project_id_str,
            files_by_label=files_by_label,
            actor_id=current_user.id,
            operation="updated",
            peso_history_before=peso_history_before,
        )

        # 3. Fetch a fresh, hydrated, and safely detached copy for the API response
        updated_project = await service.get_project_with_status(db, pk_id=project_id)
        return _attach_project_editable_flag(updated_project, current_user)

    except HTTPException as e:
        logger.error(f"PROJECT_PATCH_FAILURE: Rolling back. HTTP error: {e.detail}")
        await db.rollback()
        raise
    except Exception as e:
        logger.error(f"PROJECT_PATCH_FAILURE: Rolling back. Error: {str(e)}")
        await db.rollback()
        raise HTTPException(http_status.HTTP_400_BAD_REQUEST, detail=str(e))

@router.delete("/{pk_id}/unassign-contractor", response_model=schemas.ProjectOut)
async def unassign_contractor(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_assign_contractor)  # Only BPCL
):
    """Handles the 'Trash Bin' icon next to the assigned contractor."""
    project = await service.get(db, pk_id=pk_id)
    if not project: raise HTTPException(404, "Project not found")

    # Object-level security: Only project creator can un-assign
    if project.created_by != current_user.id:
        raise HTTPException(403, "Only the creating Engineer can un-assign.")

    result = await service.unassign_personnel(db, project=project, role_to_remove='contractor', actor_id=current_user.id)
    return _attach_project_editable_flag(result, current_user)


@router.delete("/{pk_id}/unassign-tpi", response_model=schemas.ProjectOut)
async def unassign_tpi(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_assign_tpi)  # Only BPCL
):
    """Handles the 'Trash Bin' icon next to the assigned TPI."""
    project = await service.get(db, pk_id=pk_id)
    if not project: raise HTTPException(404, "Project not found")

    if project.created_by != current_user.id:
        raise HTTPException(403, "Only the creating Engineer can un-assign.")

    result = await service.unassign_personnel(db, project=project, role_to_remove='tpi_engineer',
                                              actor_id=current_user.id)
    return _attach_project_editable_flag(result, current_user)


@router.delete("/{pk_id}", status_code=http_status.HTTP_204_NO_CONTENT)
async def delete_project(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(can_create_project)  # e.g., BPCL Engineer
):
    """
    Deletes a project ONLY if it is in Draft status.
    """
    # We add a check here to ensure only the person who created the draft can delete it
    project = await service.get(db, pk_id=pk_id)
    if project and project.created_by != current_user.id:
        raise HTTPException(http_status.HTTP_403_FORBIDDEN, "You can only delete projects you created.")

    await service.delete_draft_project(db, pk_id=pk_id, actor_id=current_user.id)
    return None


# @router.get("/{pk_id}/display", response_model=schemas.ProjectDisplayOut)
# async def get_project_for_display(
#     pk_id: int,
#     db: AsyncSession = Depends(get_db),
#     current_user: User = Depends(get_current_active_user)
# ):
#     """
#     Retrieves project data formatted as a list of Label-Value pairs for easy UI rendering.
#     """
#     display_data = await service.get_project_for_display(db, pk_id=pk_id)
#     if not display_data:
#         raise HTTPException(http_status.HTTP_404_NOT_FOUND, "Project not found")
#     return display_data