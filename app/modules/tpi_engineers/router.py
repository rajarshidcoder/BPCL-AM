import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query
from typing import List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select, func, text, or_

from app.core.database import get_db
from app.core.pagination import create_paginated_response
from app.core.enums import UserManagementPermissions
from app.modules.common.base_schemas import PaginatedResponse
from app.modules.common.base_service import SortOrder
from app.modules.users.models import User
from . import schemas
from .service import service
from ..auth.service import get_current_active_user
from .models import TpiEngineer

logger = logging.getLogger(__name__)
router = APIRouter()

is_authenticated = get_current_active_user


@router.post("/", response_model=schemas.TpiEngineerOut, status_code=status.HTTP_201_CREATED)
async def create_tpi_engineer(
        payload: schemas.TpiEngineerCreate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Creates a new TPI Engineer profile and their associated User login account."""
    try:
        tpi = await service.create_tpi_with_user(db, obj_in=payload, actor_id=current_user.id)
        logger.info(f"Admin '{current_user.email}' created new TPI Engineer '{tpi.engineer_name}' (ID: {tpi.id}).")
        return tpi
    except (IntegrityError, ValueError) as e:
        await db.rollback()
        logger.error(f"Failed to create TPI: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A TPI Engineer with this email or mobile number already exists."
        )
    except Exception as e:
        await db.rollback()
        logger.error(f"Unexpected error in create_tpi_engineer: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.get("/", response_model=PaginatedResponse[schemas.TpiEngineerListOut])
async def list_tpi_engineers(
        db: AsyncSession = Depends(get_db),
        search: Optional[str] = Query(None,
                                      description="Search by engineer name, unique ID, mobile number, or agency name"),
        asset_id: Optional[int] = Query(None, description="Filter by Asset ID"),
        geo_area_id: Optional[int] = Query(None, description="Filter by Geo Area ID"),
        sort_by: Optional[str] = Query("id",
                                       description="Field to sort by (id, engineer_name, tpi_unique_id, mobile_number, agency_name, created_date)"),
        order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
        page: int = Query(1, ge=1, description="Page number (1-indexed)"),
        per_page: int = Query(10, ge=1, le=1000, description="Items per page"),
        current_user: User = Depends(is_authenticated)
):
    """
    Retrieves a paginated list of TPI Engineers with metadata.
    Optimized to use the new Many-to-Many Asset Specialization relationship.
    """
    logger.info(f"[ROUTER] GET / - User '{current_user.email}' listing TPI engineers with pagination")

    # Build base query
    from app.modules.projects.models import Project

    query = select(service.model).where(service.model.is_deleted == 0)


    # 1. Filtering: Filter by engineers assigned to projects with this asset_id
    if asset_id:
        query = query.join(Project, service.model.projects).where(Project.asset_id == asset_id)

    # 1b. Filtering: Filter by geo_area_id if provided
    if geo_area_id:
        query = query.where(service.model.geo_area_id == geo_area_id)

    # 2. Search Filter
    if search:
        query = query.where(or_(
            service.model.engineer_name.ilike(f"%{search}%"),
            service.model.tpi_unique_id.ilike(f"%{search}%"),
            service.model.mobile_number.ilike(f"%{search}%"),
            service.model.agency_name.ilike(f"%{search}%")
        ))

    # 3. Pagination & Total Count
    count_query = select(func.count()).select_from(query.subquery())
    count_result = await db.execute(count_query)
    total_count = count_result.scalar_one()

    # 4. Fetch Paginated Data with optimized eager loading
    skip = (page - 1) * per_page
    query = service._apply_eager_loading(query)  # Service MUST load User.specialized_assets
    query = service._apply_sorting(query, sort_by, order)
    query = query.offset(skip).limit(per_page)

    result = await db.execute(query)
    # .unique() is strictly required here to handle the many-to-many join without duplicates
    tpi_engineers = result.unique().scalars().all()

    # 5. Transform to Output Schema (Memory-only mapping)
    items = []
    for tpi in tpi_engineers:
        # Extract asset names from the pre-loaded relationship in the User model
        asset_names = []
        if tpi.user and tpi.user.specialized_assets:
            asset_names = [asset.asset_name for asset in tpi.user.specialized_assets]

        tpi_dict = {
            "id": tpi.id,
            "tpi_unique_id": tpi.tpi_unique_id,
            "engineer_name": tpi.engineer_name,
            "mobile_number": tpi.mobile_number,
            "agency_name": tpi.agency_name,
            "user": tpi.user,
            "geo_area": tpi.geo_area,
            "asset_types": asset_names  # Mapped from specialized_assets
        }
        items.append(schemas.TpiEngineerListOut(**tpi_dict))

    logger.info(f"[ROUTER] SUCCESS: Retrieved {len(items)} TPI engineers (page {page}, total {total_count})")
    return create_paginated_response(items, total_count, page, per_page)
# @router.get("/", response_model=PaginatedResponse[schemas.TpiEngineerListOut])
# async def list_tpi_engineers(
#         db: AsyncSession = Depends(get_db),
#         search: Optional[str] = Query(None,
#                                       description="Search by engineer name, unique ID, mobile number, or agency name"),
#         asset_id: Optional[int] = Query(None, description="Filter by Asset ID"),
#         sort_by: Optional[str] = Query("id",
#                                        description="Field to sort by (id, engineer_name, tpi_unique_id, mobile_number, agency_name, created_date)"),
#         order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
#         page: int = Query(1, ge=1, description="Page number (1-indexed)"),
#         per_page: int = Query(50, ge=1, le=1000, description="Items per page"),
#         current_user: User = Depends(is_authenticated)
# ):
#     """
#     Retrieves a paginated list of TPI Engineers with metadata.
#     Supports filtering, sorting, and search.
#
#     Query Parameters:
#         - search: Search by engineer name, unique ID, mobile number, or agency name (case-insensitive)
#         - asset_id: Filter by Asset ID
#         - sort_by: Field to sort by (default: id)
#         - order: Sort order - asc or desc (default: desc)
#         - page: Page number (1-indexed)
#         - per_page: Items per page (max 1000)
#
#     Returns:
#         - items: List of TPI engineers for the current page
#         - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
#     """
#     logger.info(f"[ROUTER] GET / - User '{current_user.email}' listing TPI engineers with pagination")
#
#     # Build base query
#     from app.modules.projects.models import Project
#
#     query = select(service.model).where(service.model.is_deleted == 0)
#
#     # Apply asset_id filter by joining with projects
#     if asset_id:
#         query = query.join(Project, service.model.projects).where(Project.asset_id == asset_id)
#
#     # Apply search filter
#     if search:
#         query = query.where(or_(
#             service.model.engineer_name.ilike(f"%{search}%"),
#             service.model.tpi_unique_id.ilike(f"%{search}%"),
#             service.model.mobile_number.ilike(f"%{search}%"),
#             service.model.agency_name.ilike(f"%{search}%")
#         ))
#
#     # Count total
#     count_query = select(func.count()).select_from(query.subquery())
#     count_result = await db.execute(count_query)
#     total_count = count_result.scalar_one()
#
#     # Get paginated data with sorting
#     skip = (page - 1) * per_page
#     query = service._apply_eager_loading(query)
#     query = service._apply_sorting(query, sort_by, order)
#     query = query.offset(skip).limit(per_page)
#
#     result = await db.execute(query)
#     tpi_engineers = result.scalars().all()
#
#     # Convert to list output with asset types
#     items = []
#     for tpi in tpi_engineers:
#         # Compute asset types for each TPI engineer
#         asset_types = await service._get_asset_types_for_tpi(db, tpi.id)
#
#         # Create response object
#         tpi_dict = {
#             "id": tpi.id,
#             "tpi_unique_id": tpi.tpi_unique_id,
#             "engineer_name": tpi.engineer_name,
#             "mobile_number": tpi.mobile_number,
#             "agency_name": tpi.agency_name,
#             "user": tpi.user,
#             "geo_area": tpi.geo_area,
#             "asset_types": asset_types
#         }
#         items.append(schemas.TpiEngineerListOut(**tpi_dict))
#
#     logger.info(f"[ROUTER] SUCCESS: Retrieved {len(items)} TPI engineers (page {page}, total {total_count})")
#     return create_paginated_response(items, total_count, page, per_page)
    # try:
    #     return await service.get_multi(db, skip=skip, limit=limit)
    # except Exception as e:
    #     logger.error(f"Unexpected error in list_tpi_engineers: {str(e)}", exc_info=True)
    #     raise HTTPException(
    #         status_code=500,
    #         detail=f"An unexpected error occurred: {str(e)}"
    #     )


@router.get("/{pk_id}", response_model=schemas.TpiEngineerWithRelations)
async def get_tpi_engineer(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Retrieves a single TPI Engineer by ID, with all related projects."""
    try:
        db_obj = await service.get(db, pk_id=pk_id, with_relations=True)
        if not db_obj:
            logger.warning(f"User '{current_user.email}' failed to find TPI Engineer with ID: {pk_id}.")
            raise HTTPException(status.HTTP_404_NOT_FOUND, "TPI Engineer not found.")
        return db_obj
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_tpi_engineer {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.put("/{pk_id}", response_model=schemas.TpiEngineerOut)
async def update_tpi_engineer(
        pk_id: int,
        payload: schemas.TpiEngineerUpdate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Updates a TPI Engineer's profile information."""
    db_obj = await service.get(db, pk_id=pk_id)
    if not db_obj:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "TPI Engineer not found")
    try:
        updated_tpi = await service.update(db, db_obj=db_obj, obj_in=payload, actor_id=current_user.id)
        logger.info(f"Admin '{current_user.email}' updated TPI Engineer ID {pk_id}.")
        return updated_tpi
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Update failed due to a conflict with another record.")
    except Exception as e:
        logger.error(f"Unexpected error in update_tpi_engineer {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.delete("/{pk_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_tpi_engineer(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Soft deletes a TPI Engineer."""
    if current_user.role.name != "ADMIN":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only Admins can delete TPI Engineers.")
    try:
        deleted_obj = await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
        if not deleted_obj:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "TPI Engineer not found")
        logger.info(f"Admin '{current_user.email}' deleted TPI Engineer ID {pk_id}.")
        return None
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_tpi_engineer {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )