from __future__ import annotations
from sqlalchemy import ForeignKey, String, Numeric, DateTime, Boolean
from sqlalchemy.orm import relationship, Mapped, mapped_column
from datetime import datetime
from decimal import Decimal

from app.modules.common.base_models import SharedModel


class MaterialConsumption(SharedModel):
    """
    Model representing material consumption records for assets during a project period.
    Each record represents consumption of one material type.
    """
    __tablename__ = "material_consumptions"

    start_date: Mapped[DateTime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_date: Mapped[DateTime] = mapped_column(DateTime(timezone=True), nullable=False)
    
    # Foreign key to TpiEngineer (assigned to)
    tpi_id: Mapped[int | None] = mapped_column(ForeignKey("tpi_engineers.id"), nullable=True)
    
    # Foreign key to Asset (asset type)
    asset_type_id: Mapped[int | None] = mapped_column(ForeignKey("assets.id"), nullable=True)
    
    # Material details
    material_name: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(precision=12, scale=2, asdecimal=True), nullable=False)
    uom: Mapped[str] = mapped_column(String(50), nullable=False)  # Unit of Measure (Meter, Liter, etc.)
    
    # Foreign key to Status (Submitted, Approved, Rejected)
    status_id: Mapped[int | None] = mapped_column(ForeignKey("status.id"), nullable=True)
    
    # Additional info
    remarks: Mapped[str | None] = mapped_column(String(500), nullable=True)

    #flag to indicate if the record was created via bulk upload
    bulk_upload: Mapped[bool] = mapped_column(Boolean, nullable=True, default=False)


    # Relationships
    tpi_engineer: Mapped["TpiEngineer"] = relationship("TpiEngineer", foreign_keys=[tpi_id])
    asset_type: Mapped["Asset"] = relationship("Asset", foreign_keys=[asset_type_id])
    status: Mapped["Status"] = relationship("Status", foreign_keys=[status_id])
