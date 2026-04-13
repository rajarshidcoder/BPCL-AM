from __future__ import annotations
from typing import Optional, List
from datetime import date
from sqlalchemy import String, ForeignKey, Integer, Date, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB
from app.modules.common.base_models import SharedModel


class MasterActivity(SharedModel):
    """
    Blueprint registry for construction tasks categorized by asset type.
    This serves as the central configuration for all possible work steps.
    """
    __tablename__ = "master_activities"

    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), index=True)
    name: Mapped[str] = mapped_column(String(100), index=True)

class SiteActivity(SharedModel):
    """
    Primary transactional store for all construction technical data and evidence.
    """
    __tablename__ = "site_activities"

    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    master_activity_id: Mapped[int] = mapped_column(ForeignKey("master_activities.id"), index=True)

    status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), index=True)
    record_date: Mapped[date] = mapped_column(Date, index=True)

    # Stores technical data points (Numeric/Text/Enum values)
    activity_details: Mapped[dict] = mapped_column(JSONB, default={}, server_default='{}')

    # Stores reference keys to files in Azure (Categorized by label)
    activity_attachments: Mapped[dict] = mapped_column(JSONB, default={}, server_default='{}')

    master_activity: Mapped["MasterActivity"] = relationship()
    status: Mapped["Status"] = relationship(lazy="joined")

    __table_args__ = (
        Index("idx_site_activity_composite", "site_id", "master_activity_id", "record_date"),
    )