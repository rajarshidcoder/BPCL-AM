from __future__ import annotations
from typing import Optional

from sqlalchemy import String, ForeignKey
from sqlalchemy.orm import relationship, Mapped, mapped_column

from app.modules.common.base_models import SharedModel


class Contractor(SharedModel):
    """Represents a contractor vendor, including their agency."""
    __tablename__ = "contractors"


    contractor_unique_id: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    agency_name: Mapped[str] = mapped_column(String(255), nullable=False)

    #  KEPT THESE 
    contractor_name: Mapped[str] = mapped_column(index=True)
    mobile_number: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    address: Mapped[str | None]
    city: Mapped[str | None]
    state: Mapped[str | None]
    pincode: Mapped[str | None]

    #  FOREIGN KEYS 
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), unique=True)
    geo_area_id: Mapped[int | None] = mapped_column(ForeignKey("geographical_areas.id"), index=True)
    # status_id is removed for consistency with TPI

    #  RELATIONSHIPS 
    user: Mapped[Optional["User"]] = relationship(
        foreign_keys=[user_id]
    )
    geo_area: Mapped[Optional["GeographicalArea"]] = relationship(lazy="joined")
    projects: Mapped[list["Project"]] = relationship(back_populates="contractor")
    supervisors: Mapped[list["Supervisor"]] = relationship(back_populates="contractor")