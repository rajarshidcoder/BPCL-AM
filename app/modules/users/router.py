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
from app.core.enums import UserRole
from . import schemas
from .service import user_service
from ..assets.schemas import AssetOut
from ..auth.service import get_current_active_user

logger = logging.getLogger(__name__)
router = APIRouter()

is_authenticated = get_current_active_user


@router.post("/", response_model=schemas.UserRead, status_code=status.HTTP_201_CREATED)
async def create_user_for_development(
        payload: schemas.UserCreate,
        db: AsyncSession = Depends(get_db)
):
    """
    [DEVELOPMENT ONLY] Creates a new user without authentication.
    Passes a null actor_id to handle the initial bootstrap user.
    """
    try:
        # For our development endpoint, we pass None as the creator ID.
        # This simulates a system-generated user and satisfies the nullable FK.
        user = await user_service.create(db, obj_in=payload, actor_id=None)

        logger.info(f"[DEV] Created new user '{user.email}' (ID: {user.id}) with role '{user.role.value}'.")
        return user
    except IntegrityError as e:
        await db.rollback()
        logger.error(f"Failed to create user '{payload.email}'. DB Error: {e}")
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists."
        )
    except Exception as e:
        logger.error(f"Unexpected error in create_user_for_development: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500, 
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.get("/me", response_model=schemas.UserRead)
async def get_my_profile(
        current_user: User = Depends(is_authenticated)
):
    """Retrieves the profile of the currently authenticated user."""
    try:
        return current_user
    except Exception as e:
        logger.error(f"Unexpected error in get_my_profile: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.get("/", response_model=PaginatedResponse[schemas.UserRead])
async def list_users(
        db: AsyncSession = Depends(get_db),
        search: Optional[str] = Query(None, description="Search by email or full name"),
        role: Optional[str] = Query(None, description="Filter by role (ADMIN, TM, BPCL_ENGINEER, CONTRACTOR, SUPERVISOR, TPI_ENGINEER)"),
        sort_by: Optional[str] = Query("id", description="Field to sort by (id, email, full_name, created_date)"),
        order: SortOrder = Query(SortOrder.DESC, description="Sort order (asc or desc)"),
        page: int = Query(1, ge=1, description="Page number (1-indexed)"),
        per_page: int = Query(10, ge=1, le=1000, description="Items per page"),
        current_user: User = Depends(is_authenticated)
):
    """
    Retrieves a paginated list of all non-deleted users with metadata.
    Supports filtering, sorting, and search.
    
    Query Parameters:
        - search: Search by email or full name (case-insensitive)
        - role: Filter by user role (must be one of: ADMIN, TM, BPCL_ENGINEER, CONTRACTOR, SUPERVISOR, TPI_ENGINEER)
        - sort_by: Field to sort by (default: id)
        - order: Sort order - asc or desc (default: desc)
        - page: Page number (1-indexed)
        - per_page: Items per page (max 1000)
    
    Returns:
        - items: List of users for the current page
        - pagination: Metadata including total_count, page, per_page, total_pages, has_next, has_previous
    """
    from sqlalchemy import select, or_, func
    
    try:
        # RBAC: Contractors should not view the full user list
        # if current_user.role == UserRole.CONTRACTOR:
        #      raise HTTPException(
        #         status_code=status.HTTP_403_FORBIDDEN,
        #         detail="You do not have permission to view the user list."
        #     )

        # Build base query
        query = select(user_service.model).where(user_service.model.is_deleted == 0)
        
        # Apply filters with validation
        if role:
            # Convert to uppercase and validate against enum
            role_upper = role.upper()
            try:
                # Validate the role exists in the enum
                valid_role = UserRole(role_upper)
                query = query.where(user_service.model.role == valid_role)
            except ValueError:
                # Invalid role value - raise clear error message
                valid_roles = [r.value for r in UserRole]
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid role '{role}'. Valid roles are: {', '.join(valid_roles)}"
                )
        if search:
            query = query.where(or_(
                user_service.model.email.ilike(f"%{search}%"),
                user_service.model.full_name.ilike(f"%{search}%")
            ))
        
        # Count total
        count_query = select(func.count()).select_from(query.subquery())
        count_result = await db.execute(count_query)
        total_count = count_result.scalar_one()
        
        # Get paginated data with sorting
        skip = (page - 1) * per_page
        query = user_service._apply_eager_loading(query)
        query = user_service._apply_sorting(query, sort_by, order)
        query = query.offset(skip).limit(per_page)
        
        result = await db.execute(query)
        items = result.unique().scalars().all()
        
        return create_paginated_response(items, total_count, page, per_page)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in list_users: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.get("/{pk_id}", response_model=schemas.UserRead)
async def get_user_by_id(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Retrieves a single user by their unique integer ID."""
    # Horizontal Privilege Escalation Check:
    if current_user.role != UserRole.ADMIN and current_user.id != pk_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to view this user profile."
        )

    try:
        user = await user_service.get(db, pk_id=pk_id, with_relations=True)
        if not user:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"User with ID {pk_id} not found")
        return user
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_user_by_id {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )
@router.get("/me/assigned-assets", response_model=List[AssetOut])
async def get_my_assigned_assets(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user)
):
    """
    Retrieves a list of unique asset types associated with the projects
    the current user is assigned to. This is used to populate the sidebar.
    """
    try:
        # We will need a new service method for this complex query.
        return await user_service.get_assigned_asset_types_for_user(db, user=current_user)
    except Exception as e:
        logger.error(f"Unexpected error in get_my_assigned_assets: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.patch("/{pk_id}", response_model=schemas.UserRead)
async def update_user(
        pk_id: int,
        payload: schemas.UserUpdate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Updates user details. Safe endpoint: cannot update role/is_active."""
    # 1. Horizontal Privilege Escalation Check:
    # Users can only update their own profile unless they are ADMIN.
    if current_user.role != UserRole.ADMIN and current_user.id != pk_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to update this user."
        )

    try:
        user = await user_service.get(db, pk_id=pk_id)
        if not user:
            raise HTTPException(status_code=404, detail=f"User with ID {pk_id} not found")
        
        updated_user = await user_service.update(db, db_obj=user, obj_in=payload, actor_id=current_user.id)
        logger.info(f"User {pk_id} updated by user {current_user.id}")
        return updated_user
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in update_user {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.patch("/{pk_id}/admin", response_model=schemas.UserRead)
async def update_user_admin(
        pk_id: int,
        payload: schemas.UserAdminUpdate,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """
    Administrative update endpoint.
    Allows updating sensitive fields like role and is_active.
    Requires ADMIN role.
    """
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Admins can perform administrative updates."
        )

    try:
        user = await user_service.get(db, pk_id=pk_id)
        if not user:
            raise HTTPException(status_code=404, detail=f"User with ID {pk_id} not found")
        
        updated_user = await user_service.update(db, db_obj=user, obj_in=payload, actor_id=current_user.id)
        logger.info(f"ADMIN User {current_user.id} updated User {pk_id} (including sensitive fields)")
        return updated_user
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in update_user_admin {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


@router.delete("/{pk_id}", response_model=schemas.UserRead)
async def delete_user(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Soft deletes a user by setting is_deleted=1 and is_active=0."""
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only Admins can delete users."
        )

    try:
        deleted_user = await user_service.delete_user(db, pk_id=pk_id, actor_id=current_user.id)
        logger.info(f"User {pk_id} soft deleted by user {current_user.id}")
        return deleted_user
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_user {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )