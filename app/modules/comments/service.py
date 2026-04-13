from __future__ import annotations
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, Select
from typing import List
from app.modules.common.base_service import BaseService
from .models import Comment
from .schemas import CommentCreate, CommentUpdate
from ..contractors.models import Contractor
from ..supervisor.models import Supervisor
from ..tpi_engineers.models import TpiEngineer
from ...core.enums import UserRole
import logging

logger = logging.getLogger(__name__)


class CommentService(BaseService[Comment, CommentCreate, CommentUpdate]):
    """Service layer for comment business logic."""

    def _apply_eager_loading(self, query: Select) -> Select:
        """Eagerly loads the author (creator) for every comment."""
        return super()._apply_eager_loading(query)

    async def get_for_owner(
            self, db: AsyncSession, *, owner_type: str, owner_id: int
    ) -> List[Comment]:
        """
        Retrieves the complete, ordered history of all comments for a specific owner.

        This method is highly optimized to prevent the N+1 query problem by batch-fetching
        all necessary related data in a constant number of queries, regardless of the
        number of comments.
        """
        try:
            # Step 1: Fetch all comments and their authors ('creator') in a single query.
            query = self._apply_eager_loading(select(self.model)).where(
                self.model.owner_type == owner_type,
                self.model.owner_id == owner_id,
                self.model.is_deleted == 0
            ).order_by(self.model.created_date.asc())

            result = await db.execute(query)
            comments = result.scalars().all()

            if not comments:
                return []

            # Step 2: Collect all unique user IDs from the fetched comments.
            user_ids = {c.created_by for c in comments if c.creator}
            if not user_ids:
                return comments  # Return early if no creators to look up.

            # Step 3: Batch-fetch all required profile data in one query per role.
            # We create in-memory lookup maps (hash tables) for O(1) access later.

            contractor_map = {
                row.user_id: row.contractor_unique_id
                for row in await db.execute(
                    select(Contractor.user_id, Contractor.contractor_unique_id)
                    .where(Contractor.user_id.in_(user_ids))
                )
            }

            supervisor_map = {
                row.user_id: row.supervisor_unique_id
                for row in await db.execute(
                    select(Supervisor.user_id, Supervisor.supervisor_unique_id)
                    .where(Supervisor.user_id.in_(user_ids))
                )
            }

            tpi_map = {
                row.user_id: row.tpi_unique_id
                for row in await db.execute(
                    select(TpiEngineer.user_id, TpiEngineer.tpi_unique_id)
                    .where(TpiEngineer.user_id.in_(user_ids))
                )
            }

            # Step 4: Enrich the 'creator' object on each comment in memory.
            for comment in comments:
                if not comment.creator:
                    continue

                user_id = comment.created_by
                role = comment.creator.role
                role_unique_id = None

                if role == UserRole.CONTRACTOR:
                    role_unique_id = contractor_map.get(user_id)
                elif role == UserRole.SUPERVISOR:
                    role_unique_id = supervisor_map.get(user_id)
                elif role == UserRole.TPI_ENGINEER:
                    role_unique_id = tpi_map.get(user_id)

                # Dynamically attach the found ID. Pydantic will pick this up during serialization.
                comment.creator.role_unique_id = role_unique_id

            return comments
        except Exception as e:
            logger.error(f"Error fetching comments for owner {owner_type}/{owner_id}: {str(e)}", exc_info=True)
            raise e

service = CommentService(Comment)