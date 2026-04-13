"""Generic utility functions for populating comment/remark fields on any object."""

import logging
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.enums import UserRole
from app.modules.comments.service import service as comment_service

logger = logging.getLogger(__name__)


async def populate_comment_fields(db: AsyncSession, obj: any, owner_type: str, owner_id: int) -> None:
    """
    Fetches comment history and populates remark fields on any object.
    
    Populates:
    - comments: List of all comments
    - last_remark: Text of the most recent comment
    - remarks: Most recent comment from a BPCL_ENGINEER
    - tm_remark: Most recent comment from a TM
    
    Args:
        db: AsyncSession for database operations
        obj: Object to populate with comment fields
        owner_type: Type of owner (e.g., 'project', 'site')
        owner_id: ID of the owner
    """
    try:
        history = await comment_service.get_for_owner(db, owner_type=owner_type, owner_id=owner_id)
        obj.comments = history
        obj.last_remark = history[-1].text if history else None
        
        # Derive BPCL (EO) and TM remarks from history
        obj.remarks = next(
            (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.BPCL_ENGINEER),
            None
        )
        obj.tm_remark = next(
            (c.text for c in reversed(history) if c.creator and c.creator.role == UserRole.TM),
            None
        )
    except Exception as e:
        logger.error(f"Error populating comment fields for {owner_type} {owner_id}: {str(e)}", exc_info=True)
        obj.comments = None
        obj.last_remark = None
        obj.remarks = None
        obj.tm_remark = None
