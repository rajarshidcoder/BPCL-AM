from __future__ import annotations
from typing import TYPE_CHECKING, Optional, List

from sqlalchemy import String, Enum as SQLEnum, Table, Column, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

from app.modules.common.base_models import SharedModel
from app.core.enums import UserRole


if TYPE_CHECKING:
    from app.modules.contractors.models import Contractor
    from app.modules.supervisor.models import Supervisor
    from app.modules.tpi_engineers.models import TpiEngineer
    from app.modules.auth.models import RefreshToken
    from app.modules.assets.models import Asset


user_asset_association = Table(
    "user_asset_association",
    Base.metadata,
    Column("user_id", ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("asset_id", ForeignKey("assets.id", ondelete="CASCADE"), primary_key=True),
)
class User(SharedModel):
    """Represents a user account and its link to an application-specific role."""
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    full_name: Mapped[str | None]
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=True)
    role: Mapped[UserRole] = mapped_column(SQLEnum(UserRole, name="user_role_enum", create_constraint=True), nullable=False)
    admin_id: Mapped[Optional[int]] = mapped_column(nullable=True)  # For potential future use in admin-specific features
    mobile_number: Mapped[str] = mapped_column(String(20), unique=True, index=True, nullable=True)
    specialized_assets: Mapped[List["Asset"]] = relationship(
        "Asset",
        secondary=user_asset_association,
        lazy="selectin",
        backref="specialized_users"
    )
    # Relationships to role-specific models (lazy loading to avoid circular imports)
    contractor: Mapped[Optional[Contractor]] = relationship(
        "Contractor",
        foreign_keys="Contractor.user_id",
        lazy="selectin",
        uselist=False,
        viewonly=True
    )
    supervisor: Mapped[Optional[Supervisor]] = relationship(
        "Supervisor",
        foreign_keys="Supervisor.user_id",
        lazy="selectin",
        uselist=False,
        viewonly=True
    )
    tpi_engineer: Mapped[Optional[TpiEngineer]] = relationship(
        "TpiEngineer",
        foreign_keys="TpiEngineer.user_id",
        lazy="selectin",
        uselist=False,
        viewonly=True
    )

    # Relationship to refresh tokens (using string-based type hint to avoid circular import)
    refresh_tokens = relationship(
        "RefreshToken",
        back_populates="user",
        cascade="all, delete-orphan"
    )
    
