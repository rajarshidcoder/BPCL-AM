from __future__ import annotations
from sqlalchemy import ForeignKey, DateTime, Integer, String
from sqlalchemy.orm import declared_attr, relationship, Mapped, mapped_column
from sqlalchemy.sql import func

from app.core.database import Base

class SharedModel(Base):
    """
    An abstract base model that provides common, reusable columns for auditing
    and soft-delete functionality to all inheriting models.
    """
    __abstract__ = True

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    created_date: Mapped[DateTime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_date: Mapped[DateTime | None] = mapped_column(DateTime(timezone=True), onupdate=func.now())
    is_active: Mapped[int] = mapped_column(default=1, server_default='1')
    is_deleted: Mapped[int] = mapped_column(default=0, server_default='0')

    @declared_attr
    def created_by(cls) -> Mapped[int | None]:
        """The ID of the user who created the record. Nullable for system-generated records."""
        return mapped_column(ForeignKey("users.id"), nullable=True)

    @declared_attr
    def updated_by(cls) -> Mapped[int | None]:
        """The ID of the user who last updated the record."""
        return mapped_column(ForeignKey("users.id"), nullable=True)

    @declared_attr
    def creator(cls) -> Mapped["User"]:
        return relationship(
            "User",
            primaryjoin=f"foreign({cls.__name__}.created_by) == User.id",
            lazy="selectin"  # It's better to be explicit about loading strategy
        )

    @declared_attr
    def updater(cls) -> Mapped["User"]:
        return relationship(
            "User",
            primaryjoin=f"foreign({cls.__name__}.updated_by) == User.id",
            lazy="selectin"
        )
    
