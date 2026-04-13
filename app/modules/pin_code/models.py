from __future__ import annotations
from app.modules.common.base_models import SharedModel
from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

class PincodeMaster(SharedModel):
    __tablename__ = "pincode_master"
 
    pincode: Mapped[str] = mapped_column(String(6), index=True, unique=False)
    city: Mapped[str] = mapped_column(String(100)) # District
    state: Mapped[str] = mapped_column(String(100))