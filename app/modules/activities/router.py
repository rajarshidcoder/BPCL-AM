import logging
from datetime import date
from typing import List, Optional, Dict, Any, Union

from fastapi import APIRouter, Depends, HTTPException, status, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.database import get_db
from app.core.enums import UserRole
from app.modules.users.models import User
from .service import service, activity_slug
from .schemas import ActivityDisplayOut, ApprovedProfileOut
from ..auth.service import get_current_active_user
from . import schemas
from app.modules.common.base_service import SortOrder


logger = logging.getLogger(__name__)
router = APIRouter()

# --- Security Dependencies ---
is_authenticated = get_current_active_user

async def contractor_only(user: User = Depends(is_authenticated)):
    """Ensures only Contractors or site Supervisors can modify construction logs."""
    if user.role not in [UserRole.CONTRACTOR, UserRole.SUPERVISOR]:
        raise HTTPException(status_code=403, detail="Only Contractor or Supervisor can perform this action.")
    return user

async def supervisor_only(user: User = Depends(is_authenticated)):
    if user.role != UserRole.SUPERVISOR:
        raise HTTPException(status_code=403, detail="Only Supervisor can perform this action.")
    return user

async def tpi_only(user: User = Depends(is_authenticated)):
    if user.role != UserRole.TPI_ENGINEER:
        raise HTTPException(status_code=403, detail="Only TPI can perform this action.")
    return user
@router.post("/submit-day", status_code=status.HTTP_200_OK)
async def finalize_daily_progress_report(
    payload: schemas.DPRSubmissionRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(contractor_only)
):
    """
       Finalizes all activities for a specific day across one or more sites.
       """
    return await service.submit_day_to_tpi(db, payload.site_ids, payload.start_date, payload.activity_ids, user.id)

# 1. UPSERT ACTIVITY (Dashboard Form Workflow)
@router.post("/site/{site_id}/{activity_name}", response_model=schemas.ActivityOut, status_code=status.HTTP_201_CREATED)
@router.patch("/site/{site_id}/{activity_name}", response_model=schemas.ActivityOut, status_code=status.HTTP_200_OK)
async def log_construction_work(
    site_id: int,
    activity_name: str,
    payload: schemas.ActivitySubmission,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(contractor_only)
):
    """
    Primary endpoint for all 8 construction activities.
    - Logic: If a record exists for this Site + Activity + Date, it updates. Else, it creates.
    - Handles the 2-phase Trenchless (HDD) gate (Status 25 -> 24 -> 23).
    """
    # Guard: Only Supervisors can create/update 'Create Equipment' activities
    if activity_slug(activity_name) == "create-equipment" and user.role != UserRole.SUPERVISOR:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Supervisors can create or update 'Create Equipment' activities."
        )

    logger.info(f"ROUTER: {user.email} submitting {activity_name} for Site {site_id}")
    return await service.upsert_activity(
        db,
        site_id=site_id,
        activity_name=activity_name,
        payload=payload,
        actor_id=user.id
    )



# 3. VIRTUAL DPR VIEW (Grouping Logic)
@router.get("/dpr-view", response_model=schemas.DPRPaginatedResponse)
async def view_consolidated_daily_report(
    start_date: Optional[date] = Query(None, description="Start date of the DPR range"),
    end_date: Optional[date] = Query(None, description="End date of the DPR range"),
    site_ids: Optional[List[int]] = Query(None, alias="site_ids", description="Filter by one or more site IDs"),
    project_id: Optional[int] = Query(None, description="Filter by project PK (int)"),
    search_project: Optional[str] = Query(None, description="Search by project name or project code (string project_id)"),
    search_site: Optional[str] = Query(None, description="Search by site name or string site_id"),
    status_filter: Optional[List[str]] = Query(None, alias="status", description="Filter by status names (e.g. submitted-to-tpi, sent-for-rework, rework-submitted, approved)"),
    activity_name_filter: Optional[List[str]] = Query(None, alias="activity_name", description="Filter by activity names"),
    page: int = Query(1, ge=1, description="Page number"),
    size: int = Query(10, ge=1, le=1000, description="Items per page"),
    sort_order: SortOrder = Query(SortOrder.DESC, description="Sort order by record_date"),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(is_authenticated)
):
    """
    Returns a grouped view of all activities performed within a date range.
    Used by TPI and Contractors to view the 'Daily Progress Report' (DPR).
    """
    return await service.get_virtual_dpr(
        db, user, site_ids=site_ids, start_date=start_date, end_date=end_date,
        status_filter=status_filter, project_id=project_id, search_project=search_project,
        search_site=search_site, activity_name_filter=activity_name_filter, page=page, size=size,
        sort_order=sort_order
    )

@router.get("/master-activities", response_model=List[Dict[str, Any]])
async def get_master_activities(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(is_authenticated)
):
    """Returns only construction activities (steel pipeline) from master_activities table."""
    from app.modules.activities.models import MasterActivity
    from app.modules.utils.dashboard_helpers import ASSET_LAYOUTS
    construction_names = {n.lower() for n in ASSET_LAYOUTS["STEEL PIPELINE"]["groups"]["Construction Activities"]}
    results = (await db.execute(select(MasterActivity).order_by(MasterActivity.id))).scalars().all()
    return [{"id": r.id, "name": r.name, "asset_id": r.asset_id} for r in results if r.name.lower() in construction_names]

# 4. APPROVED PROFILES POPUP (Linear Gating)
@router.get("/site/{site_id}/approved-profiles", response_model=List[ApprovedProfileOut])
async def get_approved_trenchless_ranges(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(is_authenticated)
):
    return await service.get_approved_trenchless_profiles(db, site_id=site_id)
# @router.get("/site/{site_id}/approved-profiles", response_model=List[Dict[str, Any]])
# async def get_approved_trenchless_ranges(
#     site_id: int,
#     db: AsyncSession = Depends(get_db),
#     user: User = Depends(is_authenticated)
# ):
#     """
#     Figma Logic: Returns the list of chainage ranges with approved drawings (Status 24).
#     Required before starting any Trenchless (HDD) construction work.
#     """
#     return await service.get_approved_trenchless_profiles(db, site_id=site_id)

@router.get("/site/{site_id}", response_model=Union[ActivityDisplayOut, schemas.SiteActivityPaginatedResponse])
async def list_site_activities(
    site_id: int,
    activity_name: Optional[str] = None,
    laying_methodology: Optional[str] = None,
    activity_id: Optional[int] = None,
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=1000),
    sort_by: Optional[str] = Query("record_date"),
    order: SortOrder = Query(SortOrder.DESC),
    search_name: Optional[str] = Query(None, description="Search length_km or laying_methodology"),
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    status_id: Optional[List[int]] = Query(None),
    created_by: Optional[List[int]] = Query(None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(is_authenticated)
):
    #  Validation: activity_id cannot be combined with other filters
    if activity_id and (activity_name or laying_methodology or search_name or status_id or start_date or end_date or created_by):
        raise HTTPException(
            status_code=400,
            detail="Cannot combine 'activity_id' with other filters. Use activity_id alone to fetch a specific record."
        )

    result = await service.list_site_activities(
        db,
        site_id=site_id,
        activity_name=activity_name,
        laying_methodology=laying_methodology,
        activity_id=activity_id,
        page=page,
        size=size,
        sort_by=sort_by,
        order=order,
        search_name=search_name,
        start_date=start_date,
        end_date=end_date,
        status_id=status_id,
        created_by_ids=created_by
    )

    if activity_id:
        if not result:
            raise HTTPException(status_code=404, detail="Activity not found.")
        return result[0]

    return result
# @router.get("/site/{site_id}", response_model=List[schemas.ActivityDisplayOut])
# async def list_site_activities(
#     site_id: int,
#     activity_name: Optional[str] = Query(None),
#     laying_methodology: Optional[str] = Query(None, description="Filter by 'open-trench' or 'trenchless'"),
#     activity_id: Optional[int] = None,
#     db: AsyncSession = Depends(get_db),
#     user: User = Depends(is_authenticated)
# ):
#     """
#     Unified Activity Timeline:
#     Returns Daily Work logs nested with their corresponding Approved Feasibility Designs.
#     """
#     return await service.list_site_activities(
#         db,
#         site_id=site_id,
#         activity_name=activity_name,
#         laying_methodology=laying_methodology,
#         activity_id=activity_id
#     )
# async def list_site_activities(
#     site_id: int,
#     activity_name: Optional[str] = Query(None, description="Filter by specific task (e.g. 'Welding')"),
#     db: AsyncSession = Depends(get_db),
#     user: User = Depends(is_authenticated)
# ):
#     """
#     Lists all hydrated construction logs for a site.
#     Returns the 'Label-Value' pairs and 'Last Remark' snippet for each row.
#     """
#     return await service.list_site_activities(db, site_id=site_id, activity_name=activity_name)

@router.get("/site/{site_id}/inventory", response_model=List[Dict[str, Any]])
async def get_site_activity_inventory(
    site_id: int,
    activity: Optional[List[str]] = Query(None, alias="activities"),
    status: Optional[List[int]] = Query(None, alias="status"),
    methodology: Optional[List[str]] = Query(None, alias="methodology", description="Filter by laying methodology: 'open-trench' or 'trenchless'"),
    db: AsyncSession = Depends(get_db),
    current_user = Depends(is_authenticated)
):
    """
    Unified Inventory API for all construction and testing needs.
    Example: .../inventory?activities=Backfilling&statuses=9
    Example (Filter UI): .../inventory?statuses=5&statuses=13&statuses=6
    Example (Methodology): .../inventory?methodology=open-trench
    """
    return await service.get_activity_inventory_pool(
        db,
        site_id=site_id,
        activity_names=activity,
        status_ids=status,
        methodology=[activity_slug(m) for m in methodology] if methodology else None
    )

@router.get("/site/{site_id}/chainages", response_model=List[schemas.EligibleActivityOut])
async def get_eligible_activities_for_equipment(
    site_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(is_authenticated)
):
    """
    Returns a list of Trenching/Stringing activities that can have equipment attached.
    """
    return await service.get_eligible_activities(db, site_id=site_id)

# 6. GET DETAIL BY ID (must be after specific sub-resource routes)
@router.get("/site/{site_id}/{activity_id}", response_model=schemas.ActivityDisplayOut)
async def get_activity_log_details(
    site_id: int,
    activity_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(is_authenticated)
):
    obj = await service.get_by_id(db, pk_id=activity_id)
    if not obj:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Activity log not found.")

    if obj.site_id != site_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Activity not found for this site.")

    return obj

# 7. DELETE DRAFT
@router.delete("/{activity_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_activity_draft(
    activity_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(contractor_only)
):
    """
    Deletes an activity log.
    Only permitted if the status is 3 (Draft).
    Submitted records are permanent for audit purposes.
    """
    await service.delete_activity_log(db, pk_id=activity_id, actor=user)
    return None

@router.put("/{activity_id}/location-coordinates/{equipment_id}", response_model=schemas.ActivityOut)
async def update_equipment_location_coordinates(
    activity_id: int,
    equipment_id: str,
    payload: schemas.LocationCoordinatesUpdateRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(supervisor_only)
):
    """
    Updates location coordinates and remarks for a specific equipment.
    Automatically generates equipment number and sets status to 'captured'.
    """
    return await service.update_equipment_location_coordinates(
        db, 
        pk_id=activity_id, 
        equipment_id=equipment_id, 
        payload=payload, 
        actor_id=user.id
    )


@router.patch("/{activity_id}/equipment/submit", response_model=schemas.ActivityOut)
async def supervisor_submit_equipment(
    activity_id: int,
    payload: schemas.EquipmentBatchStatusUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(supervisor_only)
):
    """
    Unified supervisor equipment submission.
    Auto-determines target status based on current equipment status:
      - Captured → Submitted to TPI
      - Sent for rework → Rework submitted
    """
    return await service.supervisor_submit_equipment(
        db, 
        pk_id=activity_id, 
        payload=payload, 
        actor_id=user.id
    )

@router.patch("/{activity_id}/equipment/tpi-status", 
             response_model=schemas.ActivityOut, 
             status_code=200)
async def tpi_equipment_status_update(
    activity_id: int,
    payload: schemas.TPIEquipmentStatusUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(tpi_only)
):
    """
    TPI (Third Party Inspector) approval/rework for individual equipment items.
    action='approve' → Approved, action='rework' → Sent for rework.
    """
    return await service.tpi_equipment_status_update(
        db, 
        pk_id=activity_id, 
        payload=payload, 
        actor_id=user.id
    )
@router.get("/site/{site_id}/form-state/{activity_name}", response_model=schemas.ActivityFormState)
async def get_activity_form_state(
    site_id: int,
    activity_name: str,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """
    Returns all data needed to render an activity form:
    - Pre-fills draft data.
    - Provides the list for the 'Select Chainage' popup.
    - Includes a flag to enable/disable the Trenchless drawing section.
    """
    return await service.get_form_state(db, site_id=site_id, activity_name=activity_name)
