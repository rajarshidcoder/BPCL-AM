from __future__ import annotations
from typing import Optional

from sqlalchemy import String, ForeignKey, Boolean, JSON, Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.modules.common.base_models import SharedModel


class Notification(SharedModel):
    """
    Represents a notification for a user about system events.
    Notifications are triggered by various events like assignments, status changes, etc.
    """
    __tablename__ = "notifications"

    # Core notification fields
    message: Mapped[str] = mapped_column(String, nullable=False)
    owner_role: Mapped[str] = mapped_column(String(50), nullable=False)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False, index=True)
    seen: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false', index=True)

    # Context fields - these help identify what the notification is about
    asset_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id"), nullable=True, index=True)
    site_id: Mapped[int | None] = mapped_column(ForeignKey("sites.id"), nullable=True, index=True)
    
    # Metadata for additional flexible data storage
    meta_data: Mapped[dict] = mapped_column(JSON, default=dict, server_default='{}')

    # Relationships
    owner: Mapped["User"] = relationship(
        "User",
        foreign_keys=[owner_id],
        lazy="selectin"
    )
    
    project: Mapped[Optional["Project"]] = relationship(
        "Project",
        foreign_keys=[project_id],
        lazy="selectin"
    )
    
    site: Mapped[Optional["Site"]] = relationship(
        "Site",
        foreign_keys=[site_id],
        lazy="selectin"
    )
