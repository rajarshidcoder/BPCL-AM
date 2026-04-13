from __future__ import annotations
from typing import Optional, List
from sqlalchemy import String, ForeignKey, Integer, Date, JSON, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import Numeric
from decimal import Decimal
from datetime import date
from app.modules.common.base_models import SharedModel


class PneumaticTest(SharedModel):
    __tablename__ = "pneumatic_test_activities"

    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), nullable=False, index=True)
    status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), nullable=False, index=True)

    activity_date: Mapped[date] = mapped_column(Date, nullable=False)
    holding_pressure: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    holding_time: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    media_keys: Mapped[Optional[List[str]]] = mapped_column(JSON)

    oem_vendor_radio: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')
    oem_vendor_name: Mapped[Optional[str]] = mapped_column(String(100))   

    site: Mapped["Site"] = relationship(back_populates="pneumatic_test_activities")
    status: Mapped["Status"] = relationship(lazy="joined")