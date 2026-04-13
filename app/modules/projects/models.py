from __future__ import annotations
from typing import Optional

from sqlalchemy import String, ForeignKey, Date, Numeric, Integer, JSON, Text, DateTime
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from sqlalchemy.dialects.postgresql import JSONB
from app.modules.common.base_models import SharedModel
from app.core.database import Base


class Project(SharedModel):
    __tablename__ = "projects"

    project_id: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    project_name: Mapped[str] = mapped_column(index=True)

    # Core Data
    street_address: Mapped[str | None]
    city: Mapped[str | None]
    state: Mapped[str | None]
    pincode: Mapped[str | None] = mapped_column(String(10))
    demand_scm: Mapped[float | None] = mapped_column(Numeric(10, 0)) # 0.0 to 9999.0
    # demand_scm: Mapped[int | None] = mapped_column(Integer)
    start_date: Mapped[Date | None] = mapped_column(Date)
    target_date: Mapped[Date | None] = mapped_column(Date)
    progress_percent: Mapped[int] = mapped_column(Integer, default=0, server_default='0')

    project_details: Mapped[dict] = mapped_column(JSONB, default={}, server_default='{}')
    # Foreign Keys
    asset_id: Mapped[int] = mapped_column(ForeignKey("assets.id"), index=True)
    geo_area_id: Mapped[int] = mapped_column(ForeignKey("geographical_areas.id"), index=True)
    status_id: Mapped[int] = mapped_column(ForeignKey("status.id"), index=True)

    contractor_id: Mapped[int | None] = mapped_column(ForeignKey("contractors.id"), index=True)
    tpi_engineer_id: Mapped[int | None] = mapped_column(ForeignKey("tpi_engineers.id"), index=True)
    supervisor_id: Mapped[int | None] = mapped_column(ForeignKey("supervisors.id"), index=True)

    peso_doc_path: Mapped[Optional[str]] = mapped_column(String(512))
    project_document_paths: Mapped[list[str]] = mapped_column(JSON, default=[], server_default='[]')
    area_name: Mapped[Optional[str]] = mapped_column(String(255))

    # Relationships
    asset: Mapped["Asset"] = relationship(lazy="joined")
    geo_area: Mapped["GeographicalArea"] = relationship(lazy="joined")
    status: Mapped["Status"] = relationship(lazy="joined")

    # Children
    sites: Mapped[list["Site"]] = relationship(back_populates="project")

    contractor: Mapped[Optional["Contractor"]] = relationship(back_populates="projects")
    tpi_engineer: Mapped[Optional["TpiEngineer"]] = relationship(back_populates="projects")
    supervisor: Mapped[Optional["Supervisor"]] = relationship(back_populates="projects")


class ProjectEditHistory(Base):
    """Audit trail for EO updates on tracked project fields."""

    __tablename__ = "project_edit_history"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    history_type: Mapped[str] = mapped_column(String(50), default="project", server_default="project", index=True)
    field_name: Mapped[str] = mapped_column(String(100))
    previous_value: Mapped[Optional[str]] = mapped_column(Text)
    updated_value: Mapped[Optional[str]] = mapped_column(Text)
    previous_document_path: Mapped[Optional[str]] = mapped_column(String(512))
    updated_document_path: Mapped[Optional[str]] = mapped_column(String(512))
    updated_by_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_date: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)



