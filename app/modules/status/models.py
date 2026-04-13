from __future__ import annotations
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.modules.common.base_models import SharedModel

class Status(SharedModel):
    """Represents a master status record for workflows and states."""
    __tablename__ = "status"

    status_name: Mapped[str] = mapped_column(String(100), unique=True, index=True, nullable=False)
    status_description: Mapped[str | None]