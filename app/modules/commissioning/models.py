from __future__ import annotations
from typing import Optional, List
from sqlalchemy import String, ForeignKey, Date, JSON, Boolean, Numeric
from sqlalchemy.orm import Mapped, mapped_column, relationship
from datetime import date
from app.modules.common.base_models import SharedModel


class Commissioning(SharedModel):
    __tablename__ = "commissioning_activities"

    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), nullable=False, index=True)
    status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), nullable=False, index=True)
    activity_date: Mapped[date] = mapped_column(Date, nullable=False)

    hookup_date: Mapped[Optional[date]] = mapped_column(Date)
    is_hookup_steel_pipeline: Mapped[bool] = mapped_column(Boolean, default=False)
    is_ij_installed: Mapped[bool] = mapped_column(Boolean, default=False)
    is_valve_above_ground: Mapped[bool] = mapped_column(Boolean, default=False)
    is_tf_installed: Mapped[bool] = mapped_column(Boolean, default=False)
    is_safety_signage_board_installed: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    is_boundary_wall_fencing_complete: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    is_review_from_onm_done: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')

    # Active Stream: True = Stream A, False = Stream B
    active_stream: Mapped[bool] = mapped_column(Boolean, default=True, server_default='true')

    # Stream A Details (Original Columns preserved)
    lel_percent: Mapped[Optional[float]] = mapped_column(Numeric(5, 2))
    inlet_pressure_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    outlet_pressure_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    pressure_safety_valve_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    active_regulator_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    monitor_regulator_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))

    # Stream B Details (New Columns)
    stream_b_lel_percent: Mapped[Optional[float]] = mapped_column(Numeric(5, 2))
    stream_b_inlet_pressure_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    stream_b_outlet_pressure_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    stream_b_psv_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    stream_b_active_regulator_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))
    stream_b_monitor_regulator_bar: Mapped[Optional[float]] = mapped_column(Numeric(10, 2))

    methane_percent: Mapped[Optional[float]] = mapped_column(Numeric(5, 2))
    oxygen_percent: Mapped[Optional[float]] = mapped_column(Numeric(5, 2))

    meter_serial_number: Mapped[Optional[str]] = mapped_column(String(100))
    initial_meter_reading: Mapped[Optional[float]] = mapped_column(Numeric(15, 4))
    ocr_initial_meter_reading: Mapped[Optional[float]] = mapped_column(Numeric(15, 4))

    image_keys: Mapped[Optional[List[str]]] = mapped_column(JSON)
    meter_image_keys: Mapped[Optional[List[str]]] = mapped_column(JSON)
    report_keys: Mapped[Optional[List[str]]] = mapped_column(JSON)

    oem_vendor_radio: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    oem_vendor_name: Mapped[Optional[str]] = mapped_column(String(100))

    site: Mapped["Site"] = relationship(back_populates="commissioning_activities")
    status: Mapped["Status"] = relationship(lazy="joined")