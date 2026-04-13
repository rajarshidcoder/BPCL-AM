from __future__ import annotations
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, Select
from app.modules.common.base_service import BaseService
from .models import GeoArea
from .schemas import GeoAreaCreate, GeoAreaUpdate
import logging

logger = logging.getLogger(__name__)

class GeoAreaService(BaseService[GeoArea, GeoAreaCreate, GeoAreaUpdate]):
    """Service layer for Geo Area business logic."""

    def _apply_eager_loading(self, query: Select) -> Select:
        """Explicitly defines the eager loading strategy for GeoArea."""
        return super()._apply_eager_loading(query)

    async def get_by_name(self, db: AsyncSession, *, name: str) -> GeoArea | None:
        """Retrieves a single GeoArea by its unique name."""
        try:
            query = select(self.model).where(self.model.name == name, self.model.is_deleted == 0)
            result = await db.execute(query)
            return result.scalar_one_or_none()
        except Exception as e:
            logger.error(f"Error in get_by_name: {str(e)}", exc_info=True)
            raise e

    async def upsert_from_sync(self, db: AsyncSession, data: dict) -> GeoArea:
        """
        Reuses existing BaseService methods to handle Sync.
        """
        # 1. Look for existing record by unique code
        existing = await db.scalar(
            select(self.model).where(self.model.geo_area_code == data["geo_area_code"])
        )

        # 2. Re-map the dict to your Pydantic Schema
        from .schemas import GeoAreaCreate, GeoAreaUpdate

        if existing:
            # Reuses your existing self.update()
            obj_in = GeoAreaUpdate(**data)
            return await self.update(db, db_obj=existing, obj_in=obj_in, actor_id=1)
        else:
            # Reuses your existing self.create()
            obj_in = GeoAreaCreate(**data)
            return await self.create(db, obj_in=obj_in, actor_id=1)
service = GeoAreaService(GeoArea)