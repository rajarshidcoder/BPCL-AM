import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query
from typing import List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select, or_, func

from app.core.database import get_db
from app.core.pagination import create_paginated_response
from app.modules.common.base_schemas import PaginatedResponse
from app.modules.common.base_service import SortOrder
from app.modules.users.models import User
from . import schemas
from .service import service
from ..auth.service import get_current_active_user

logger = logging.getLogger(__name__)
router = APIRouter()

is_authenticated = get_current_active_user


@router.post("/", response_model=schemas.SupervisorOut, status_code=status.HTTP_201_CREATED)
async def create_supervisor(
        payload: schemas.SupervisorCreate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Creates a new Supervisor and their associated User account."""
    logger.info(f"[ROUTER] POST / - User '{current_user.email}' is creating a supervisor for '{payload.email}'")
    try:
        logger.debug(f"[ROUTER] Calling service.create_supervisor_with_user with payload: {payload.full_name}")
        result = await service.create_supervisor_with_user(db, obj_in=payload, actor_id=current_user.id)

        logger.info(f"[ROUTER] SUCCESS: Supervisor created with ID: {result.id}")
        return result
    except (IntegrityError, ValueError) as e:
        logger.error(f"[ROUTER] Integrity/Error during creation: {str(e)}")
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A supervisor with this email or mobile number may already exist."
        )
    except Exception as e:
        logger.error(f"[ROUTER] Unexpected error during creation: {str(e)}")
        raise

@router.get("/", response_model=PaginatedResponse[schemas.SupervisorListOut])
async def list_supervisors(
        db: AsyncSession = Depends(get_db),
        search: Optional[str] = Query(None, description="Search by supervisor name, unique ID, or mobile number"),
        geo_area_id: Optional[int] = Query(None, description="Filter by Geo Area ID"),
        asset_id: Optional[int] = Query(None, description="Filter by Asset ID"),
        sort_by: Optional[str] = Query("id",
                                       description="Field to sort by (id, full_name, supervisor_unique_id, mobile_number, created_date)"),
        order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
        page: int = Query(1, ge=1, description="Page number (1-indexed)"),
        per_page: int = Query(50, ge=1, le=1000, description="Items per page"),
        current_user: User = Depends(get_current_active_user)
):
    """
    Retrieves a paginated list of supervisors with metadata.
    Optimized to use the many-to-many asset specialization relationship.
    """
    logger.info(f"[ROUTER] GET / - User '{current_user.email}' listing supervisors with pagination")

    from app.modules.projects.models import Project

    query = select(service.model).where(service.model.is_deleted == 0)


    # 1. Filtering: Keep existing join logic for asset_id filter
    if asset_id:
        query = query.join(Project, service.model.projects).where(Project.asset_id == asset_id)

    # 1b. Filtering: Filter by geo_area_id if provided
    if geo_area_id:
        query = query.where(service.model.geo_area_id == geo_area_id)

    # 2. Search Filter
    if search:
        query = query.where(or_(
            service.model.full_name.ilike(f"%{search}%"),
            service.model.supervisor_unique_id.ilike(f"%{search}%"),
            service.model.mobile_number.ilike(f"%{search}%")
        ))

    # 3. Pagination & Execution
    count_query = select(func.count()).select_from(query.subquery())
    count_result = await db.execute(count_query)
    total_count = count_result.scalar_one()

    skip = (page - 1) * per_page
    query = service._apply_eager_loading(query)  # Service must include joinedload(User.specialized_assets)
    query = service._apply_sorting(query, sort_by, order)
    query = query.offset(skip).limit(per_page)

    result = await db.execute(query)
    supervisors = result.unique().scalars().all()  # .unique() is required for many-to-many

    # --- THE OPTIMIZED LOGIC FIX ---
    items = []
    for supervisor in supervisors:
        # We now pluck the names from the pre-loaded relationship in memory.
        # No more calling the database inside this loop!
        asset_names = []
        if supervisor.user and supervisor.user.specialized_assets:
            asset_names = [asset.asset_name for asset in supervisor.user.specialized_assets]

        supervisor_dict = {
            "id": supervisor.id,
            "supervisor_unique_id": supervisor.supervisor_unique_id,
            "full_name": supervisor.full_name,
            "mobile_number": supervisor.mobile_number,
            "user": supervisor.user,
            "geo_area": supervisor.geo_area,
            "agency_name": supervisor.agency_name,
            "asset_types": asset_names  # String list: ["DRS Construction", "Steel Pipeline"]
        }
        items.append(schemas.SupervisorListOut(**supervisor_dict))

    logger.info(f"[ROUTER] SUCCESS: Retrieved {len(items)} supervisors (page {page}, total {total_count})")
    return create_paginated_response(items, total_count, page, per_page)
@router.get("/{pk_id}", response_model=schemas.SupervisorWithProjects)
async def get_supervisor(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Retrieves a single supervisor by ID, including their assigned projects."""
    logger.info(f"[ROUTER] GET /{pk_id} - User '{current_user.email}' fetching supervisor details")

    try:
        db_obj = await service.get(db, pk_id=pk_id, with_relations=True)

        if not db_obj:
            logger.warning(f"[ROUTER] Supervisor with ID {pk_id} not found")
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Supervisor not found")

        logger.info(f"[ROUTER] Successfully retrieved supervisor {pk_id}")
        return db_obj
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ROUTER] Unexpected error in get_supervisor {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


# @router.get("/by-contractor/{contractor_id}", response_model=List[schemas.SupervisorOut])
# async def get_supervisors_by_contractor(
#         contractor_id: int,
#         db: AsyncSession = Depends(get_db),
#         current_user: User = Depends(is_authenticated)
# ):
#     """Retrieves all supervisors managed by a specific contractor."""
#     logger.info(f"[ROUTER] GET /by-contractor/{contractor_id} - Requested by '{current_user.email}'")

#     try:
#         results = await service.list_by_contractor(db, contractor_id=contractor_id)

#         logger.info(f"[ROUTER] Found {len(results)} supervisors for contractor {contractor_id}")
#         return results
#     except Exception as e:
#         logger.error(f"[ROUTER] Unexpected error in get_supervisors_by_contractor {contractor_id}: {str(e)}", exc_info=True)
#         raise HTTPException(
#             status_code=500,
#             detail=f"An unexpected error occurred: {str(e)}"
#         )


@router.put("/{pk_id}", response_model=schemas.SupervisorOut)
async def update_supervisor(
        pk_id: int,
        payload: schemas.SupervisorUpdate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """
    Updates a supervisor's profile information.
    """
    logger.info(f"[ROUTER] PUT /{pk_id} - User '{current_user.email}' attempting update")

    db_obj = await service.get(db, pk_id=pk_id)
    if not db_obj:
        logger.warning(f"[ROUTER] Update failed: Supervisor ID {pk_id} does not exist.")
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Supervisor not found")

    try:
        logger.debug(f"[ROUTER] Calling service.update for ID {pk_id}")
        updated_supervisor = await service.update(db, db_obj=db_obj, obj_in=payload, actor_id=current_user.id)

        logger.debug(f"[ROUTER] Re-fetching ID {pk_id} to ensure relations are loaded")
        response_obj = await service.get(db, pk_id=updated_supervisor.id, with_relations=True)

        logger.info(f"[ROUTER] SUCCESS: User '{current_user.email}' updated Supervisor ID: {pk_id}.")
        return response_obj

    except IntegrityError as e:
        logger.error(f"[ROUTER] IntegrityError during update of ID {pk_id}: {str(e)}")
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Update failed due to a conflict with another record's unique constraints."
        )
    except Exception as e:
        logger.error(f"[ROUTER] Unexpected error during update of ID {pk_id}: {str(e)}")
        raise


@router.delete("/{pk_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_supervisor(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Soft deletes a supervisor."""
    if current_user.role.name != "ADMIN":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only Admins can delete Supervisors.")
    logger.info(f"[ROUTER] DELETE /{pk_id} - User '{current_user.email}' requested deletion")

    try:
        deleted_obj = await service.delete(db, pk_id=pk_id, actor_id=current_user.id)

        if not deleted_obj:
            logger.warning(f"[ROUTER] Delete failed: Supervisor ID {pk_id} not found")
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Supervisor not found")

        logger.info(f"[ROUTER] SUCCESS: Supervisor ID {pk_id} soft-deleted")
        return None
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[ROUTER] Unexpected error in delete_supervisor {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )