from __future__ import annotations
from typing import Optional, List
from sqlalchemy import String, ForeignKey, Text, JSON, Date, Boolean
from sqlalchemy.orm import relationship, Mapped, mapped_column
from datetime import date

from app.modules.common.base_models import SharedModel


class InstallDRS(SharedModel):
    __tablename__ = "install_drs_activities"

    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), nullable=False, index=True)
    status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), nullable=False, index=True)

    # UI: Installation Date
    installation_date: Mapped[date] = mapped_column(Date, nullable=False)
    is_marked_completed: Mapped[bool] = mapped_column(Boolean, default=False)
    # UI Dropdown: "Civil work", "Earthing", or "DRS Installation"
    sub_activity_type: Mapped[str] = mapped_column(String(100), nullable=False)

    # UI: Upload Photos (JSON list of keys/URLs)
    image_keys: Mapped[Optional[List[str]]] = mapped_column(JSON)

    # UI: Upload Work Report (JSON list of keys/URLs)
    report_keys: Mapped[Optional[List[str]]] = mapped_column(JSON)



    # Relationships
    site: Mapped["Site"] = relationship(back_populates="install_drs_activities")
    status: Mapped["Status"] = relationship(lazy="joined")