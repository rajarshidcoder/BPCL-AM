from __future__ import annotations
from sqlalchemy import String, Integer, ForeignKey, UniqueConstraint
from sqlalchemy.orm import relationship, Mapped, mapped_column
from sqlalchemy.dialects.postgresql import JSONB
from app.modules.common.base_models import SharedModel


class Asset(SharedModel):
    """
    Represents a master physical asset, which is the subject of one or more projects over its lifecycle.
    """
    __tablename__ = "assets"

    asset_name: Mapped[str] = mapped_column(index=True)
    asset_description: Mapped[str | None]

    #  Location Information 
    lat: Mapped[str | None]
    long: Mapped[str | None]
    city: Mapped[str | None] = mapped_column(index=True)
    state: Mapped[str | None] = mapped_column(index=True)
    pincode: Mapped[str | None]

    #  Foreign Keys 
    status_id: Mapped[int | None] = mapped_column(ForeignKey("status.id"), index=True)

    #  Relationships 
    projects: Mapped[list["Project"]] = relationship(back_populates="asset")

    # The relationship to Status. It's a one-way link.
    # `lazy="joined"` is a performance optimization to always load the status name.
    status: Mapped["Status"] = relationship(foreign_keys=[status_id], lazy="joined")
    activity_weightage: Mapped[dict] = mapped_column(JSONB, nullable=False)


    #  Constraints 
    __table_args__ = (
        UniqueConstraint('asset_name', 'lat', 'long', 'city', name='_asset_name_location_city_uc'),
    )