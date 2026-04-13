from __future__ import annotations
from sqlalchemy import String, Integer, Index, Boolean
from sqlalchemy.orm import Mapped, mapped_column
from app.modules.common.base_models import SharedModel


class Document(SharedModel):
    """
    Metadata registry for Azure Private Storage.
    Tracks file paths and polymorphic ownership links (Project/Site/Activity).
    """
    __tablename__ = "documents"

    file_key: Mapped[str] = mapped_column(String(512), unique=True, index=True)
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str | None] = mapped_column(String(50))
    file_size: Mapped[int | None] = mapped_column(Integer)

    owner_type: Mapped[str | None] = mapped_column(String(50), index=True)
    owner_id: Mapped[int | None] = mapped_column(Integer, index=True)

    is_viewed: Mapped[bool] = mapped_column(Boolean, default=False, server_default='false')

    __table_args__ = (
        Index("ix_doc_owner_lookup", "owner_type", "owner_id"),
    )