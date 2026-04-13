from typing import Optional
from sqlalchemy import select, func, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.models import Notification
from app.modules.notifications.schemas import NotificationCreate, NotificationUpdate
from app.core.enums import UserRole


class NotificationService:
    """Service layer for notification business logic"""

    @staticmethod
    async def create_notification(
        db: AsyncSession,
        notification_data: NotificationCreate
    ) -> Notification:
        """Create a new notification"""
        notification = Notification(**notification_data.model_dump())
        db.add(notification)
        await db.commit()
        await db.refresh(notification)
        return notification

    @staticmethod
    async def get_notifications_by_user(
        db: AsyncSession,
        user_id: int,
        skip: int = 0,
        limit: int = 20,
        seen: Optional[bool] = None,
        project_id: Optional[int] = None
    ) -> tuple[list[Notification], int, int, int]:
        """
        Get notifications for a user with filtering and pagination.
        Returns: (notifications, total_count, seen_count, unseen_count)
        
        Notifications are sorted with unseen first, then by created_date descending.
        """
        from sqlalchemy.orm import selectinload
        
        # Base query with eager loading of relationships
        query = select(Notification).options(
            selectinload(Notification.project),
            selectinload(Notification.site)
        ).where(
            and_(
                Notification.owner_id == user_id,
                Notification.is_deleted == 0
            )
        )

        # Apply filters
        filters = []
        if seen is not None:
            filters.append(Notification.seen == seen)
        if project_id is not None:
            filters.append(Notification.project_id == project_id)
        
        if filters:
            query = query.where(and_(*filters))

        # Get total count
        count_query = select(func.count()).select_from(query.subquery())
        result = await db.execute(count_query)
        total_count = result.scalar() or 0

        # Get seen and unseen counts
        seen_count_query = select(func.count()).select_from(
            select(Notification).where(
                and_(
                    Notification.owner_id == user_id,
                    Notification.is_deleted == 0,
                    Notification.seen == True
                )
            ).subquery()
        )
        unseen_count_query = select(func.count()).select_from(
            select(Notification).where(
                and_(
                    Notification.owner_id == user_id,
                    Notification.is_deleted == 0,
                    Notification.seen == False
                )
            ).subquery()
        )
        
        seen_result = await db.execute(seen_count_query)
        unseen_result = await db.execute(unseen_count_query)
        seen_count = seen_result.scalar() or 0
        unseen_count = unseen_result.scalar() or 0

        # Sort: by created_date descending (stable order regardless of seen state)
        query = query.order_by(
            Notification.created_date.desc()
        )

        # Apply pagination
        query = query.offset(skip).limit(limit)

        # Execute query
        result = await db.execute(query)
        notifications = result.scalars().all()

        return notifications, total_count, seen_count, unseen_count

    @staticmethod
    async def get_unread_count(db: AsyncSession, user_id: int) -> int:
        """Get count of unread notifications for a user"""
        query = select(func.count()).where(
            and_(
                Notification.owner_id == user_id,
                Notification.seen == False,
                Notification.is_deleted == 0
            )
        )
        result = await db.execute(query)
        return result.scalar() or 0

    @staticmethod
    async def mark_as_seen(
        db: AsyncSession,
        notification_id: int,
        user_id: int
    ) -> Optional[Notification]:
        """Mark a specific notification as seen"""
        query = select(Notification).where(
            and_(
                Notification.id == notification_id,
                Notification.owner_id == user_id,
                Notification.is_deleted == 0
            )
        )
        result = await db.execute(query)
        notification = result.scalar_one_or_none()

        if notification:
            notification.seen = True
            await db.commit()
            await db.refresh(notification)

        return notification

    @staticmethod
    async def mark_all_as_seen(db: AsyncSession, user_id: int, seen: bool = True) -> int:
        """Mark all user notifications as seen or unseen. Returns count of updated notifications."""
        from sqlalchemy import update

        stmt = (
            update(Notification)
            .where(
                and_(
                    Notification.owner_id == user_id,
                    Notification.seen == (not seen),
                    Notification.is_deleted == 0
                )
            )
            .values(seen=seen)
        )
        result = await db.execute(stmt)
        await db.commit()
        return result.rowcount

    @staticmethod
    async def delete_notification(
        db: AsyncSession,
        notification_id: int,
        user_id: int
    ) -> bool:
        """Soft delete a notification. Returns True if deleted, False if not found."""
        query = select(Notification).where(
            and_(
                Notification.id == notification_id,
                Notification.owner_id == user_id,
                Notification.is_deleted == 0
            )
        )
        result = await db.execute(query)
        notification = result.scalar_one_or_none()

        if notification:
            notification.is_deleted = 1
            await db.commit()
            return True

        return False