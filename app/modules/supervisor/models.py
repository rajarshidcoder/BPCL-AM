from __future__ import annotations
from typing import Optional

from sqlalchemy import String, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.modules.common.base_models import SharedModel


class Supervisor(SharedModel):
    """Represents an on-site supervisor managed by a contractor."""
    __tablename__ = "supervisors"

    supervisor_unique_id: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(index=True)
    mobile_number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    agency_name: Mapped[Optional[str]] = mapped_column(String(255))

    # Foreign Keys
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)
    contractor_id: Mapped[int] = mapped_column(ForeignKey("contractors.id"), index=True,nullable=True)
    geo_area_id: Mapped[int | None] = mapped_column(ForeignKey("geographical_areas.id"), index=True)
    status_id: Mapped[int | None] = mapped_column(ForeignKey("status.id"))

    # Relationships
    user: Mapped[Optional["User"]] = relationship(
        foreign_keys=[user_id]
    )

    contractor: Mapped["Contractor"] = relationship(back_populates="supervisors")
    geo_area: Mapped[Optional["GeographicalArea"]] = relationship(lazy="joined")
    status: Mapped[Optional["Status"]] = relationship(lazy="joined")
    projects: Mapped[list["Project"]] = relationship(back_populates="supervisor")

    __table_args__ = (
        UniqueConstraint("full_name", "contractor_id", name="_supervisor_contractor_uc"),
    )
