from __future__ import annotations
import logging
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError
from typing import List

from app.core.database import get_db
from app.modules.users.models import User
from ..auth.service import get_current_active_user
from . import schemas
from .service import service  # handles the simple master table (GeoArea)
from .models import GeographicalArea, GeoArea
from sqlalchemy import select
from sqlalchemy.orm import selectinload

# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

_GEO_AREA_OPTIONS = [
    selectinload(GeographicalArea.state),
    selectinload(GeographicalArea.city),
]

async def _get_all_geographical(db) -> list[GeographicalArea]:
    result = await db.execute(
        select(GeographicalArea)
        .where(GeographicalArea.is_deleted == 0)
        .options(*_GEO_AREA_OPTIONS)
    )
    return result.scalars().all()

async def _get_geographical(db, pk_id: int) -> GeographicalArea | None:
    result = await db.execute(
        select(GeographicalArea)
        .where(GeographicalArea.id == pk_id)
        .options(*_GEO_AREA_OPTIONS)
    )
    return result.scalars().first()

# ---------------------------------------------------------------------------
# Detail builder — pure function, no DB I/O, safe to call in a loop
# ---------------------------------------------------------------------------

def _assemble_detail(
    geo_area: GeographicalArea,
    master: GeoArea | None,
) -> schemas.GeographicalAreaDetailOut:
    """
    Merge a ``GeographicalArea`` (ISU hierarchy) with the ``GeoArea`` master
    record into a single unified response.  Takes a pre-fetched *master* so
    it never accesses the DB — callers are responsible for loading masters
    before calling this function.
    """
    return schemas.GeographicalAreaDetailOut(
        # ── GeographicalArea core fields ──────────────────────────────────
        id=geo_area.id,
        region_name=geo_area.region_name,
        ga_area_name=geo_area.ga_area_name,
        ga_area_code=geo_area.ga_area_code,
        state_id=geo_area.state_id,
        city_id=geo_area.city_id,
        isu_code=geo_area.isu_code,
        is_active=geo_area.is_active,
        areas=geo_area.areas,
        pincodes=geo_area.pincodes,
        # ── Resolved FK relationships ─────────────────────────────────────
        state_name=geo_area.state.state_name if geo_area.state else None,
        city_title=geo_area.city.city_title if geo_area.city else None,
        # ── Audit (SharedModel) ───────────────────────────────────────────
        created_date=geo_area.created_date,
        updated_date=geo_area.updated_date,
        creator=geo_area.creator,
        updater=geo_area.updater,
        # ── GeoArea master fields (None when no matching master exists) ───
        description=master.description if master else None,
        region=master.region if master else None,
        area=master.area if master else None,
        state=master.state if master else None,
        city=master.city if master else None,
        geo_area_code=master.geo_area_code if master else None,
    )


async def _build_detail(
    db,
    geo_area: GeographicalArea,
) -> schemas.GeographicalAreaDetailOut:
    """Single-item helper: fetches the GeoArea master then assembles detail."""
    master: GeoArea | None = await db.get(GeoArea, geo_area.id)
    return _assemble_detail(geo_area, master)


logger = logging.getLogger(__name__)
router = APIRouter()

is_authenticated = get_current_active_user


@router.post("", response_model=schemas.GeoAreaOut, status_code=status.HTTP_201_CREATED)
async def create_geo_area(
    area_in: schemas.GeoAreaCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """Creates a new Geo Area. Requires authentication."""
    try:
        existing = await service.get_by_name(db, name=area_in.name)
        if existing:
            raise HTTPException(status.HTTP_409_CONFLICT, f"Geo Area with name '{area_in.name}' already exists.")
        return await service.create(db, obj_in=area_in, actor_id=current_user.id)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A Geo Area with this name was created by another process.")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in create_geo_area: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.get("/", response_model=List[schemas.GeographicalAreaDetailOut])
async def list_geo_areas(
    db: AsyncSession = Depends(get_db),
    skip: int = 0, limit: int = 100,
    current_user: User = Depends(is_authenticated)
):
    """Retrieves a paginated list of geographical areas with all merged fields
    (ISU hierarchy, GeoArea master, resolved state/city, creator/updater).
    """
    try:
        areas = await _get_all_geographical(db)
        page = areas[skip: skip + limit]

        # Bulk-fetch all GeoArea masters for this page in a single query,
        # then build responses without any further DB I/O — avoids both the
        # N+1 problem and the asyncpg "another operation is in progress" error
        # that occurs when asyncio.gather fires concurrent ops on one session.
        page_ids = [ga.id for ga in page]
        master_rows = await db.execute(
            select(GeoArea).where(GeoArea.id.in_(page_ids))
        )
        masters: dict[int, GeoArea] = {
            m.id: m for m in master_rows.scalars().all()
        }

        return [_assemble_detail(ga, masters.get(ga.id)) for ga in page]
    except Exception as e:
        logger.error(f"Unexpected error in list_geo_areas: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.get("/{pk_id}", response_model=schemas.GeographicalAreaDetailOut)
async def get_geo_area(
    pk_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """
    Returns a unified detail response for a single geographical area.

    The payload merges:
    - ``GeographicalArea`` (ISU external hierarchy with nested areas/pincodes)
    - ``GeoArea`` master (internal label: name, description, region, area,
      resolved state and city strings, geo_area_code)
    - Resolved ``State.state_name`` and ``City.city_title`` from FK joins
    - ``creator`` / ``updater`` audit user objects
    """
    try:
        geo_area = await _get_geographical(db, pk_id)
        if not geo_area:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Geographical Area with ID {pk_id} not found.")
        return await _build_detail(db, geo_area)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in get_geo_area {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )

@router.put("/{pk_id}", response_model=schemas.GeoAreaOut)
async def update_geo_area(
    pk_id: int,
    area_in: schemas.GeoAreaUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(is_authenticated)
):
    """Updates a Geo Area."""
    try:
        db_obj = await service.get(db, pk_id=pk_id)
        if not db_obj:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Geo Area not found")
        return await service.update(db, db_obj=db_obj, obj_in=area_in, actor_id=current_user.id)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Update failed due to a conflict with another record.")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in update_geo_area {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )


# In geoarea/router.py

@router.delete("/{pk_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_geo_area(
        pk_id: int,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(is_authenticated)
):
    """Soft deletes a Geo Area."""
    if current_user.role.name != "ADMIN":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only Admins can delete Geo Areas.")
    try:
        # --- THE FIX ---
        # Call the logger that is defined in this file, not service.logger
        logger.info(f"User '{current_user.email}' attempting to delete Geo Area ID {pk_id}.")

        deleted_obj = await service.delete(db, pk_id=pk_id, actor_id=current_user.id)
        if not deleted_obj:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Geo Area with ID {pk_id} not found.",
            )

        logger.info(f"Successfully soft-deleted Geo Area ID {pk_id}.")
        return None
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error in delete_geo_area {pk_id}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"An unexpected error occurred: {str(e)}"
        )