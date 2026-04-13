from __future__ import annotations
from typing import Optional

from sqlalchemy import String, ForeignKey, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.modules.common.base_models import SharedModel

class TpiEngineer(SharedModel):
    __tablename__ = "tpi_engineers"

    # New auto-generated unique ID
    tpi_unique_id: Mapped[str] = mapped_column(String(50), unique=True, index=True)

    engineer_name: Mapped[str] = mapped_column(index=True)
    mobile_number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    agency_name: Mapped[str] = mapped_column(String(255), nullable=False) # New Agency field

    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)
    geo_area_id: Mapped[int] = mapped_column(ForeignKey("geographical_areas.id"), index=True)
    # status_id has been removed

    user: Mapped[Optional["User"]] = relationship(foreign_keys=[user_id])
    geo_area: Mapped["GeographicalArea"] = relationship(lazy="joined")
    projects: Mapped[list["Project"]] = relationship(back_populates="tpi_engineer")
# class TpiEngineer(SharedModel):
#     """Represents an independent Third-Party Inspector (TPI) profile."""
#     __tablename__ = "tpi_engineers"
#
#     engineer_name: Mapped[str] = mapped_column(index=True)
#     mobile_number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
#
#     # Foreign Keys
#     user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)
#     geo_area_id: Mapped[int] = mapped_column(ForeignKey("geo_areas.id"), index=True)
#     status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), index=True)
#
#     # Relationships
#     user: Mapped[Optional["User"]] = relationship(
#         foreign_keys=[user_id]
#     )
#     geo_area: Mapped["GeoArea"] = relationship(lazy="joined")
#     status: Mapped["Status"] = relationship(lazy="joined")
#     projects: Mapped[list["Project"]] = relationship(back_populates="tpi_engineer")
#
#     __table_args__ = (
#         UniqueConstraint("engineer_name", "geo_area_id", name="_tpi_name_area_uc"),
#     )
