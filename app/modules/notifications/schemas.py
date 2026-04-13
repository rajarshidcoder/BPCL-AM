from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field, computed_field

from app.core.enums import UserRole
from app.modules.common.base_schemas import PaginatedResponse, PaginationMetadata


# Nested schemas for project and site
class ProjectBrief(BaseModel):
    """Brief project information for notifications"""
    id: int
    project_id: str
    project_name: str
    
    class Config:
        from_attributes = True


class SiteBrief(BaseModel):
    """Brief site information for notifications"""
    id: int
    site_id: str
    site_name: str
    
    class Config:
        from_attributes = True


class NotificationBase(BaseModel):
    """Base schema for notification with common fields"""
    message: str
    asset_type: Optional[str] = None
    project_id: Optional[int] = None
    site_id: Optional[int] = None
    meta_data: dict = Field(default_factory=dict)


class NotificationCreate(NotificationBase):
    """Schema for creating a notification (internal use)"""
    owner_role: UserRole
    owner_id: int
    seen: bool = False


class NotificationUpdate(BaseModel):
    """Schema for updating a notification"""
    seen: Optional[bool] = None


class NotificationResponse(NotificationBase):
    """Schema for notification response"""
    id: int
    owner_role: UserRole
    owner_id: int
    seen: bool
    created_date: datetime
    updated_date: Optional[datetime] = None

    # Nested objects
    project: Optional[ProjectBrief] = None
    site: Optional[SiteBrief] = None

    @computed_field
    @property
    def is_new(self) -> bool:
        """True when the notification has not been seen yet.
        Derived from `seen` — no model column needed.
        """
        return not self.seen

    class Config:
        from_attributes = True


class NotificationPaginationMetadata(PaginationMetadata):
    """Extended pagination metadata with notification-specific counts"""
    seen_count: int = Field(..., description="Total number of seen notifications")
    unread_count: int = Field(..., description="Total number of unread notifications")


class NotificationListResponse(PaginatedResponse[NotificationResponse]):
    """Paginated notification list response with extended metadata"""
    pagination: NotificationPaginationMetadata


class UnreadCountResponse(BaseModel):
    """Schema for unread notification count"""
    unread_count: int


class MarkAllSeenResponse(BaseModel):
    """Schema returned after marking all notifications as seen.
    Carries the new unread_count (always 0) so the client can
    clear the 'New' badge/label without a second request.
    """
    updated_count: int
    unread_count: int = 0
