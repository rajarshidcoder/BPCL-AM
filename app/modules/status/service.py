from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, Select
import logging

logger = logging.getLogger(__name__)

from app.modules.common.base_service import BaseService
from .models import Status
from .schemas import StatusCreate, StatusUpdate


class StatusService(BaseService[Status, StatusCreate, StatusUpdate]):
    """Provides business logic for managing master status records."""

    def _apply_eager_loading(self, query: Select) -> Select:
        """Ensures audit relationships are eagerly loaded."""
        return super()._apply_eager_loading(query)

    async def get_by_name(
        self,
        db: AsyncSession,
        *,
        name: str,
    ) -> Status | None:
        """Retrieves a non-deleted status by its unique name."""
        try:
            query = select(self.model).where(self.model.status_name == name)
            if hasattr(self.model, "is_deleted"):
                query = query.where(self.model.is_deleted == 0)
            result = await db.execute(query)
            return result.scalar_one_or_none()
        except Exception as e:
            logger.error(f"Error in get_by_name: {str(e)}", exc_info=True)
            raise e


status_service = StatusService(Status)
async def get_status_by_name(db: AsyncSession, name: str) -> Status | None:
    """A convenience helper function for use in other services."""
    return await status_service.get_by_name(db, name=name)