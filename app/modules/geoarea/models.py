from __future__ import annotations
from sqlalchemy import (
    String,
    Integer,
    Boolean,
    ForeignKey,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from typing import List, Optional
from app.modules.common.base_models import SharedModel

class GeoArea(SharedModel):
    """Represents a master geographical location, structured hierarchically."""
    __tablename__ = "geo_areas"

    name: Mapped[str] = mapped_column(unique=True, index=True, nullable=False)
    description: Mapped[str | None]
    region: Mapped[str | None] = mapped_column(index=True)
    area: Mapped[str | None] = mapped_column(index=True)
    state: Mapped[str | None] = mapped_column(index=True)
    city: Mapped[str | None] = mapped_column(index=True)
    geo_area_code: Mapped[int | None] = mapped_column(index=True)
    
# ==========================
# STATE
# ==========================
 
class State(SharedModel):
    __tablename__ = "states"
 
    state_code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
 
    state_name: Mapped[str] = mapped_column(String(150), unique=True, index=True)
 
    cities: Mapped[List["City"]] = relationship(
        back_populates="state",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
 
    geographical_areas: Mapped[List["GeographicalArea"]] = relationship(
        back_populates="state",
        lazy="selectin",
    )
 
 
# ==========================
# CITY
# ==========================
 
class City(SharedModel):
    __tablename__ = "cities"
 
    __table_args__ = (UniqueConstraint("city_title", "state_id"),)
 
    city_code: Mapped[str] = mapped_column(String(20), unique=True, index=True)
 
    city_title: Mapped[str] = mapped_column(String(150), index=True)
 
    district_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
 
    state_id: Mapped[int] = mapped_column(ForeignKey("states.id"), index=True)
 
    state: Mapped["State"] = relationship(back_populates="cities")
 
    geographical_areas: Mapped[List["GeographicalArea"]] = relationship(
        back_populates="city",
        lazy="selectin",
    )
 
 
# ==========================
# GEOGRAPHICAL AREA
# ==========================
 
class GeographicalArea(SharedModel):
    __tablename__ = "geographical_areas"
 
    region_name: Mapped[str] = mapped_column(String(150), index=True)
 
    ga_area_name: Mapped[str] = mapped_column(String(150), index=True)
 
    ga_area_code: Mapped[str] = mapped_column(String(50), unique=True, index=True)
 
    state_id: Mapped[int] = mapped_column(ForeignKey("states.id"), index=True)
 
    city_id: Mapped[int] = mapped_column(ForeignKey("cities.id"), index=True)
 
    isu_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
 
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
 
    state: Mapped["State"] = relationship(back_populates="geographical_areas")
 
    city: Mapped["City"] = relationship(back_populates="geographical_areas")
 
    areas: Mapped[List["Area"]] = relationship(
        back_populates="geographical_area",
        cascade="all, delete-orphan",
        lazy="selectin",
    )
 
    pincodes: Mapped[List["Pincode"]] = relationship(
        back_populates="geographical_area",
        lazy="selectin",
    )
 
 
# ==========================
# AREA
# ==========================
 
class Area(SharedModel):
    __tablename__ = "areas"
 
    __table_args__ = (UniqueConstraint("area_name", "geographical_area_id"),)
 
    geographical_area_id: Mapped[int] = mapped_column(ForeignKey("geographical_areas.id"), index=True)
 
    area_name: Mapped[str] = mapped_column(String(150), index=True)
 
    area_code: Mapped[str] = mapped_column(String(50), unique=True, index=True)
 
    isu_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
 
    cycle_start_day: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
 
    cycle_no_of_months: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
 
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
 
    geographical_area: Mapped["GeographicalArea"] = relationship(back_populates="areas")
 
    pincodes: Mapped[List["Pincode"]] = relationship(back_populates="area",lazy="selectin",)
 
 
# ==========================
# PINCODE
# ==========================
 
class Pincode(SharedModel):
    __tablename__ = "pincodes"
 
    __table_args__ = (UniqueConstraint("pincode", "area_id"),)
 
    geographical_area_id: Mapped[int] = mapped_column(ForeignKey("geographical_areas.id"), index=True)
 
    area_id: Mapped[int] = mapped_column(ForeignKey("areas.id"), index=True)
 
    pincode: Mapped[str] = mapped_column( String(10), index=True)
 
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
 
    geographical_area: Mapped["GeographicalArea"] = relationship(back_populates="pincodes")
 
    area: Mapped["Area"] = relationship(back_populates="pincodes")
 
 
# ==========================
# ISU AREA MAPPING (DENORMALIZED CLIENT TABLE)
# ==========================
 
class ISUAreaMapping(SharedModel):
    __tablename__ = "isu_area_mapping"
 
    ga_area_code: Mapped[str] = mapped_column(String(50), index=True)
 
    ga_area_name: Mapped[str] = mapped_column(String(150))
 
    state_code: Mapped[str] = mapped_column(String(20))
 
    state_name: Mapped[str] = mapped_column(String(150))
 
    city_code: Mapped[str] = mapped_column(String(20))
 
    city: Mapped[str] = mapped_column(String(150))
 
    area_code: Mapped[str] = mapped_column(String(50))
 
    area_name: Mapped[str] = mapped_column(String(150))
 
    pincode: Mapped[str] = mapped_column(String(10))
 
    is_gasified: Mapped[bool] = mapped_column(Boolean, default=False)
 

    