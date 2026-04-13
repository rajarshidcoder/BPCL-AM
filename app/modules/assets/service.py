from __future__ import annotations
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, Select
from sqlalchemy.orm import selectinload
from app.modules.comments.service import service as comment_service
from app.modules.common.base_service import BaseService
from .models import Asset
from .schemas import AssetCreate, AssetUpdate
import logging

logger = logging.getLogger(__name__)

class AssetService(BaseService[Asset, AssetCreate, AssetUpdate]):
    """Service layer for asset-related business logic."""

    async def get_with_history(self, db: AsyncSession, pk_id: int) -> Asset | None:
        """Fetches the Asset with polymorphic comments and last_remark for UI history."""
        # Fetch the Asset with standard relations (Project, GeoArea, Status)
        obj = await self.get(db, pk_id=pk_id, with_relations=True)
        
        if obj:
            # Fetch polymorphic comments/reviews for this asset
            # Get both asset-level comments and weights approval comments
            asset_comments = await comment_service.get_for_owner(
                db, 
                owner_type="asset",  # General asset comments
                owner_id=pk_id
            )
            
            weights_comments = await comment_service.get_for_owner(
                db,
                owner_type="weights",  # Activity weightage approval comments
                owner_id=pk_id
            )
            
            # Combine all comments and sort by created_date (most recent last)
            all_comments = asset_comments + weights_comments
            all_comments.sort(key=lambda c: c.created_date)
            
            obj.comments = all_comments
            obj.last_remark = all_comments[-1].text if all_comments else None
        
        return obj

    def _apply_eager_loading(self, query: Select) -> Select:
        """Applies eager loading for the Asset model's relationships."""
        query = super()._apply_eager_loading(query)
        return query.options(selectinload(self.model.projects))

    async def get_by_name(self, db: AsyncSession, *, name: str) -> Asset | None:
        """Retrieves a single asset by its unique name."""
        try:
            query = select(self.model).where(self.model.asset_name == name, self.model.is_deleted == 0)
            result = await db.execute(query)
            return result.scalar_one_or_none()
        except Exception as e:
            logger.error(f"Error fetching asset by name {name}: {str(e)}", exc_info=True)
            raise e

asset_service = AssetService(Asset)