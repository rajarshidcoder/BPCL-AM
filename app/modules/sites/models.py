from __future__ import annotations
from typing import Optional, List
from datetime import datetime
from sqlalchemy import String, ForeignKey, DateTime, Enum as SAEnum, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB

from app.modules.common.base_models import SharedModel
from app.core.enums import UserRole

class SitePersonnelAssociation(SharedModel):
    __tablename__ = "site_personnel_associations"

    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    role: Mapped[UserRole] = mapped_column(SAEnum(UserRole), nullable=False)

    site: Mapped["Site"] = relationship(back_populates="personnel")
    user: Mapped["User"] = relationship(lazy="joined", foreign_keys=[user_id])

class Site(SharedModel):
    __tablename__ = "sites"

    site_id: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    site_name: Mapped[str] = mapped_column(index=True)

    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), nullable=False, index=True)
    status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), index=True)
    geo_area_id: Mapped[int] = mapped_column(ForeignKey("geographical_areas.id"), index=True)

    start_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    target_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    site_details: Mapped[dict] = mapped_column(JSONB, default={}, server_default='{}')
    pre_construction_docs: Mapped[dict] = mapped_column(JSONB, default={}, server_default='{}')

    are_pre_construction_docs_submitted: Mapped[bool] = mapped_column(Boolean, default=False, server_default='f')

    project: Mapped["Project"] = relationship(back_populates="sites")
    status: Mapped["Status"] = relationship(lazy="joined")
    geo_area: Mapped["GeographicalArea"] = relationship(lazy="joined")

    personnel: Mapped[List["SitePersonnelAssociation"]] = relationship(
        back_populates="site",
        cascade="all, delete-orphan",
        lazy="selectin"
    )

    install_drs_activities: Mapped[List["InstallDRS"]] = relationship(back_populates="site")
    nitrogen_purging_activities: Mapped[List["NitrogenPurging"]] = relationship(back_populates="site")
    toolbox_talks: Mapped[List["ToolboxTalk"]] = relationship(back_populates="site")
    equipments: Mapped[List["Equipment"]] = relationship(back_populates="site")
    pneumatic_test_activities: Mapped[List["PneumaticTest"]] = relationship(back_populates="site")
    commissioning_activities: Mapped[List["Commissioning"]] = relationship(back_populates="site")