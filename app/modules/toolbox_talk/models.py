from __future__ import annotations
from typing import List, Optional
from sqlalchemy import String, ForeignKey, Text, Date
from sqlalchemy.dialects.postgresql import JSONB  # Use JSONB for better performance in Postgres
from sqlalchemy.orm import Mapped, mapped_column, relationship
from datetime import date

from app.modules.common.base_models import SharedModel
from app.core.database import Base


class ToolboxTalk(SharedModel):
    __tablename__ = "toolbox_talks"

    # Foreign Keys
    site_id: Mapped[int] = mapped_column(ForeignKey("sites.id"), nullable=False, index=True)
    status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), nullable=False, index=True)

    # UI Fields
    talk_date: Mapped[date] = mapped_column(Date, nullable=True)  # <--- ADDED: Matches 'Date' in UI
    activity_type: Mapped[str] = mapped_column(String(100), nullable=True)  # Matches 'Activity' dropdown
    work_permit_no: Mapped[Optional[str]] = mapped_column(String(100))  # Matches 'Work permit no'

    # Text Areas (Use Text/String for large content)
    activity_details: Mapped[str] = mapped_column(Text, nullable=True)  # Matches 'Details of the activity'
    hazard_description: Mapped[str] = mapped_column(Text, nullable=True)  # Matches 'Hazard description'
    control_measures: Mapped[str] = mapped_column(Text, nullable=True)  # Matches 'Control measures'

    # Media Tab: Stores keys for the 3rd tab
    media_keys: Mapped[Optional[list]] = mapped_column(JSONB)

    # --- Relationships ---
    site: Mapped["Site"] = relationship(back_populates="toolbox_talks")
    status: Mapped["Status"] = relationship(lazy="joined")

    # Participants Tab: Link to child table
    participants: Mapped[List["ToolboxParticipant"]] = relationship(
        back_populates="toolbox_talk",
        cascade="all, delete-orphan",
    )


class ToolboxParticipant(Base):
    __tablename__ = "toolbox_participants"

    id: Mapped[int] = mapped_column(primary_key=True)
    toolbox_talk_id: Mapped[int] = mapped_column(ForeignKey("toolbox_talks.id"), nullable=True)
    participant_name: Mapped[str] = mapped_column(String(150), nullable=True)

    toolbox_talk: Mapped["ToolboxTalk"] = relationship(back_populates="participants")