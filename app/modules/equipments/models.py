from __future__ import annotations
from typing import List, Optional
from sqlalchemy import String, ForeignKey, Integer, Date, Boolean, Numeric, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from datetime import date
from app.modules.common.base_models import SharedModel


class Equipment(SharedModel):
    __tablename__ = "equipment"

    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), nullable=False, index=True)
    status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), nullable=False, index=True)

    activity_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    equipment_number: Mapped[str] = mapped_column(String(100), index=True)
    drs_capacity_scmh: Mapped[int] = mapped_column(Integer, default=0)
    is_meter_available: Mapped[bool] = mapped_column(Boolean, default=True)
    latitude: Mapped[Optional[float]] = mapped_column(Numeric(10, 6))
    longitude: Mapped[Optional[float]] = mapped_column(Numeric(10, 6))

    sub_equipments: Mapped[List["SubEquipment"]] = relationship(
        back_populates="equipment", cascade="all, delete-orphan", lazy="select"
    )
    site: Mapped["Site"] = relationship(back_populates="equipments")
    status: Mapped["Status"] = relationship(lazy="joined")


class SubEquipment(SharedModel):
    __tablename__ = "sub_equipments"

    equipment_id: Mapped[int] = mapped_column(ForeignKey("equipment.id"), nullable=False)
    sub_equipment_number: Mapped[str] = mapped_column(String(100), nullable=False)
    sub_equipment_type: Mapped[str] = mapped_column(String(50), nullable=False)

    serial_number: Mapped[Optional[str]] = mapped_column(String(100))
    ocr_serial_number: Mapped[Optional[str]] = mapped_column(String(100))
    capacity_scmh: Mapped[Optional[int]] = mapped_column(Integer)
    gauge_type: Mapped[Optional[str]] = mapped_column(String(50))
    calibration_start_date: Mapped[Optional[date]] = mapped_column(Date)
    calibration_end_date: Mapped[Optional[date]] = mapped_column(Date)

    media_keys: Mapped[Optional[list]] = mapped_column(JSONB)
    other_details: Mapped[Optional[dict]] = mapped_column(JSONB)
    regulator_type: Mapped[Optional[str]] = mapped_column(String(50), default=None)

    equipment: Mapped["Equipment"] = relationship(back_populates="sub_equipments")
 
    
    # Fire extinguisher: calibration/refiling report, hydrotesting report, dates
    calibration_report_keys: Mapped[Optional[list]] = mapped_column(JSONB)
    calibration_refiling_report_keys: Mapped[Optional[list]] = mapped_column(JSONB)
    hydrotesting_report_keys: Mapped[Optional[list]] = mapped_column(JSONB)
    hydrotesting_date: Mapped[Optional[date]] = mapped_column(Date)
    due_date: Mapped[Optional[date]] = mapped_column(Date)