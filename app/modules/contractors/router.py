import logging
from fastapi import APIRouter, Depends, HTTPException, status, Query
from typing import List, Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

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


@router.post("/", response_model=schemas.ContractorOut, status_code=status.HTTP_201_CREATED)
async def create_contractor(
        payload: schemas.ContractorCreate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Creates a new Contractor and their associated User account."""
    logger.info(f"User '{current_user.email}' is creating a new contractor: {payload.contractor_name}")
    try:
        new_contractor = await service.create_contractor_with_user(
            db, obj_in=payload, actor_id=current_user.id
        )
        logger.info(f"SUCCESS: Contractor '{new_contractor.contractor_name}' (ID: {new_contractor.id}) created.")
        return new_contractor

    except IntegrityError as e:
        await db.rollback()
        error_detail = str(e.orig).lower()
        detail_message = "A database conflict occurred. Please check unique fields."

        if "users_email_key" in error_detail:
            detail_message = "A user with this email already exists."
        elif "contractors_mobile_number_key" in error_detail:
            detail_message = "A contractor with this mobile number already exists."
        elif "contractors_geo_area_id_fkey" in error_detail:
            detail_message = f"The provided Geographical Area ID ({payload.geo_area_id}) is invalid."

        logger.error(f"FAILURE on create: {detail_message} | DB Error: {error_detail}")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail_message)

    except ValueError as e:
        logger.warning(f"Validation error on create: {str(e)}")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error in create_contractor: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

#
# @router.get("/", response_model=PaginatedResponse[schemas.ContractorListOut])
# async def list_contractors(
#         db: AsyncSession = Depends(get_db),
#         search: Optional[str] = Query(None, description="Search by contractor name or mobile"),
#         geo_area_id: Optional[int] = Query(None, description="Filter by Geo Area ID"),
#         asset_id: Optional[int] = Query(None, description="Filter by Asset ID"),
#         sort_by: Optional[str] = Query("id", description="Field to sort by (id, contractor_name, created_date)"),
#         order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
#         page: int = Query(1, ge=1, description="Page number (1-indexed)"),
#         per_page: int = Query(50, ge=1, le=1000, description="Items per page"),
#         current_user: User = Depends(is_authenticated)
# ):
#     """
#     Retrieves a paginated list of contractors with metadata.
#     Supports filtering, sorting, and search.
#
#     Query Parameters:
#         - search: Search by contractor name or mobile number (case-insensitive)
#         - geo_area_id: Filter by Geo Area ID
#         - asset_id: Filter by Asset ID
#         - sort_by: Field to sort by (default: id)
#         - order: Sort order - asc or desc (default: desc)
#         - page: Page number (1-indexed)
#         - per_page: Items per page (max 1000)
#
#     Returns:
#         - items: List of contractors for the current page
#         - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
#     """
#     from sqlalchemy import select, or_, func
#
#     try:
#         logger.debug(f"User '{current_user.email}' is fetching paginated contractors.")
#
#         # Build base query
#         from app.modules.projects.models import Project
#
#         query = select(service.model).where(service.model.is_deleted == 0)
#
#         # Apply asset_id filter by joining with projects
#         if asset_id:
#             query = query.join(Project, service.model.projects).where(Project.asset_id == asset_id)
#
#         # Apply filters
#         if geo_area_id:
#             query = query.where(service.model.geo_area_id == geo_area_id)
#         if search:
#             query = query.where(or_(
#                 service.model.contractor_name.ilike(f"%{search}%"),
#                 service.model.mobile_number.ilike(f"%{search}%")
#             ))
#
#         # Count total
#         count_query = select(func.count()).select_from(query.subquery())
#         count_result = await db.execute(count_query)
#         total_count = count_result.scalar_one()
#
#         # Get paginated data with sorting
#         skip = (page - 1) * per_page
#         query = service._apply_eager_loading(query)
#         query = service._apply_sorting(query, sort_by, order)
#         query = query.offset(skip).limit(per_page)
#
#         result = await db.execute(query)
#         items = result.unique().scalars().all()
#
#         logger.info(f"Returning page {page} with {len(items)} contractors (total: {total_count}).")
#         return create_paginated_response(items, total_count, page, per_page)
#     except Exception as e:
#         logger.error(f"Unexpected error in list_contractors: {str(e)}", exc_info=True)
#         raise HTTPException(
#             status_code=500,
#             detail=f"An unexpected error occurred: {str(e)}"
#         )
@router.get("/", response_model=PaginatedResponse[schemas.ContractorListOut])
async def list_contractors(
        db: AsyncSession = Depends(get_db),
        search: Optional[str] = Query(None, description="Search by contractor name or mobile"),
        geo_area_id: Optional[int] = Query(None, description="Filter by Geo Area ID"),
        asset_id: Optional[int] = Query(None, description="Filter by Asset ID"),
        sort_by: Optional[str] = Query("id", description="Field to sort by (id, contractor_name, created_date)"),
        order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
        page: int = Query(1, ge=1, description="Page number (1-indexed)"),
        per_page: int = Query(10, ge=1, le=1000, description="Items per page"),
        current_user: User = Depends(is_authenticated)
):
    """
    Retrieves a paginated list of contractors with metadata.
    Optimized to display specialized asset types from the many-to-many relationship.
    """
    from sqlalchemy import select, or_, func
    from app.modules.projects.models import Project

    try:
        logger.debug(f"User '{current_user.email}' is fetching paginated contractors.")

        # 1. Base Query
        query = select(service.model).where(service.model.is_deleted == 0)

        # 2. Filtering Logic
        # Filter by contractors currently assigned to projects of this asset_id
        if asset_id:
            query = query.join(Project, service.model.projects).where(Project.asset_id == asset_id)

        if geo_area_id:
            query = query.where(service.model.geo_area_id == geo_area_id)

        if search:
            query = query.where(or_(
                service.model.contractor_name.ilike(f"%{search}%"),
                service.model.mobile_number.ilike(f"%{search}%"),
                service.model.agency_name.ilike(f"%{search}%")
            ))

        # 3. Pagination: Count total records
        count_query = select(func.count()).select_from(query.subquery())
        count_result = await db.execute(count_query)
        total_count = count_result.scalar_one()

        # 4. Fetch Paginated Data with optimized eager loading
        skip = (page - 1) * per_page
        # Service must load joinedload(Contractor.user).selectinload(User.specialized_assets)
        query = service._apply_eager_loading(query)
        query = service._apply_sorting(query, sort_by, order)
        query = query.offset(skip).limit(per_page)

        result = await db.execute(query)
        # .unique() is required because of the Many-to-Many joins
        contractors = result.unique().scalars().all()

        # 5. Transform to Output Schema (Logic performed in memory)
        items = []
        for con in contractors:
            # Pluck asset names from the pre-loaded relationship
            asset_names = []
            if con.user and con.user.specialized_assets:
                asset_names = [asset.asset_name for asset in con.user.specialized_assets]

            # Construct the flat list item
            contractor_dict = {
                "id": con.id,
                "contractor_unique_id": con.contractor_unique_id,
                "contractor_name": con.contractor_name,
                "agency_name": con.agency_name,
                "mobile_number": con.mobile_number,
                "user": con.user,
                "geo_area": con.geo_area,
                "asset_types": asset_names,  # From many-to-many links
                "created_date": con.created_date
            }
            items.append(schemas.ContractorListOut(**contractor_dict))

        logger.info(f"Returning page {page} with {len(items)} contractors.")
        return create_paginated_response(items, total_count, page, per_page)

    except Exception as e:
        logger.error(f"Unexpected error in list_contractors: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail="Internal server error while fetching contractors."
        )

@router.get("/{pk_id}", response_model=schemas.ContractorWithRelations)
async def get_contractor(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Retrieves a single Contractor with all details."""
    try:
        logger.debug(f"User '{current_user.email}' is fetching details for Contractor ID {pk_id}.")
        db_obj = await service.get(db, pk_id=pk_id, with_relations=True)
        if not db_obj:
            logger.warning(f"Not Found: User '{current_user.email}' failed to find Contractor ID {pk_id}.")
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Contractor not found.")
        return db_obj
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_contractor {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.put("/{pk_id}", response_model=schemas.ContractorOut)
async def update_contractor(
        pk_id: int,
        payload: schemas.ContractorUpdate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Updates a Contractor's profile information."""
    logger.info(f"User '{current_user.email}' is updating Contractor ID {pk_id}.")
    db_obj = await service.get(db, pk_id=pk_id)
    if not db_obj:
        logger.warning(f"Not Found: User '{current_user.email}' failed to update non-existent Contractor ID {pk_id}.")
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Contractor not found")

    try:
        # The base service's update method only flushes, so we must commit here.
        updated_contractor = await service.update(db, db_obj=db_obj, obj_in=payload, actor_id=current_user.id)
        await db.commit()
        await db.refresh(updated_contractor)  # Ensure the object is fresh from the DB

        logger.info(f"SUCCESS: Contractor ID {pk_id} updated.")
        # Re-fetch with all relations for a complete response
        return await service.get(db, pk_id=updated_contractor.id, with_relations=True)

    except IntegrityError as e:
        await db.rollback()
        error_detail = str(e.orig).lower()
        detail_message = "Update failed due to a conflict with another record's unique constraints (e.g., mobile number)."
        logger.error(f"FAILURE on update: {detail_message} | DB Error: {error_detail}")
        raise HTTPException(status.HTTP_409_CONFLICT, detail=detail_message)
    except Exception as e:
        logger.error(f"Unexpected error in update_contractor {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.delete("/{pk_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_contractor(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Soft deletes a Contractor."""
    if current_user.role.name != "ADMIN":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only Admins can delete Contractors.")
    try:
        logger.info(f"User '{current_user.email}' is deleting Contractor ID {pk_id}.")
        db_obj = await service.get(db, pk_id=pk_id)
        if not db_obj:
            logger.warning(f"Not Found: User '{current_user.email}' failed to delete non-existent Contractor ID {pk_id}.")
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Contractor not found")

        await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
        await db.commit()  # The delete service only flushes, so we must commit.

        logger.info(f"SUCCESS: Contractor ID {pk_id} soft-deleted.")
        return None
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_contractor {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )