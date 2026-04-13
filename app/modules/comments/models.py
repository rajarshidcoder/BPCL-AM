from __future__ import annotations
from sqlalchemy import String, Integer, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.modules.common.base_models import SharedModel

class Comment(SharedModel):
    """Represents a comment or remark made by a user on another object."""
    __tablename__ = "comments"

    text: Mapped[str] = mapped_column(Text, nullable=False)

    # Polymorphic relationship to link a comment to any other model.
    owner_type: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    owner_id: Mapped[int] = mapped_column(Integer, index=True, nullable=False)