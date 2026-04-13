from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from math import ceil

from app.core.database import get_db
from app.modules.auth.service import get_current_user
from app.modules.users.models import User
from app.modules.notifications.service import NotificationService
from app.modules.notifications.schemas import (
    NotificationResponse,
    NotificationListResponse,
    NotificationPaginationMetadata,
    UnreadCountResponse,
    MarkAllSeenResponse
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("/me", response_model=NotificationListResponse)
async def get_my_notifications(
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    per_page: int = Query(20, ge=1, le=100, description="Number of items per page"),
    seen: Optional[bool] = Query(None, description="Filter by seen status"),
    project_id: Optional[int] = Query(None, description="Filter by project ID"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Get current user's notifications with pagination and filtering.
    
    - Unseen notifications appear first
    - Results are sorted by creation date (newest first) within each seen/unseen group
    - Returns pagination metadata with total count, seen count, and unseen count
    """
    # Convert page to skip
    skip = (page - 1) * per_page
    
    notifications, total, seen_count, unseen_count = await NotificationService.get_notifications_by_user(
        db=db,
        user_id=current_user.id,
        skip=skip,
        limit=per_page,
        seen=seen,
        project_id=project_id
    )

    # Calculate pagination metadata
    total_pages = ceil(total / per_page) if per_page > 0 and total > 0 else 0
    
    pagination = NotificationPaginationMetadata(
        total_count=total,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        has_next=page < total_pages,
        has_previous=page > 1,
        seen_count=seen_count,
        unread_count=unseen_count
    )

    return NotificationListResponse(
        items=notifications,
        pagination=pagination
    )


@router.get("/me/unread-count", response_model=UnreadCountResponse)
async def get_unread_count(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Get count of unread notifications for current user"""
    count = await NotificationService.get_unread_count(db, current_user.id)
    return UnreadCountResponse(unread_count=count)


@router.patch("/{notification_id}/seen", response_model=NotificationResponse)
async def mark_notification_as_seen(
    notification_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Mark a specific notification as seen"""
    notification = await NotificationService.mark_as_seen(
        db=db,
        notification_id=notification_id,
        user_id=current_user.id
    )

    if not notification:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found"
        )

    return notification


@router.patch("/mark-all-seen", response_model=MarkAllSeenResponse)
async def mark_all_notifications_as_seen(
    seen: bool = Query(True, description="Set to true to mark all as seen, false to mark all as unseen"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Mark all user notifications as seen or unseen.
    Returns updated_count and the resulting unread_count.
    """
    updated_count = await NotificationService.mark_all_as_seen(db, current_user.id, seen=seen)
    unread_count = 0 if seen else await NotificationService.get_unread_count(db, current_user.id)
    return MarkAllSeenResponse(updated_count=updated_count, unread_count=unread_count)


@router.delete("/{notification_id}")
async def delete_notification(
    notification_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """Delete a notification (soft delete)"""
    deleted = await NotificationService.delete_notification(
        db=db,
        notification_id=notification_id,
        user_id=current_user.id
    )

    if not deleted:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found"
        )

    return {"message": "Notification deleted successfully"}
