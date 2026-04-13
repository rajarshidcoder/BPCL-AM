from __future__ import annotations
from typing import Optional, List
from sqlalchemy import String, ForeignKey, Integer, Date, JSON, Boolean, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from datetime import date
from app.modules.common.base_models import SharedModel


class NitrogenPurging(SharedModel):
    __tablename__ = "nitrogen_purging_activities"

    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), nullable=False, index=True)
    status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), nullable=False, index=True)

    activity_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)

    # UI: Upload leak testing report (PDF)
    report_keys: Mapped[Optional[List[str]]] = mapped_column(JSON)
    # UI: Uploaded inspection photos (PNG/JPG)
    image_keys: Mapped[Optional[List[str]]] = mapped_column(JSON)

    # Task Verification Checkboxes from Figma
    regulator_operating_successfully: Mapped[bool] = mapped_column(Boolean, default=False)
    no_leakage: Mapped[bool] = mapped_column(Boolean, default=False)

    oem_vendor_radio: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    oem_vendor_name: Mapped[Optional[str]] = mapped_column(String(100))

    site: Mapped["Site"] = relationship(back_populates="nitrogen_purging_activities")
    status: Mapped["Status"] = relationship(lazy="joined")