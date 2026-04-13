from __future__ import annotations
from pydantic import BaseModel, Field
from typing import Optional
from app.modules.common.base_schemas import BaseOut
from datetime import datetime
from app.modules.common.base_schemas import UserInfo


class GeoAreaBase(BaseModel):
    """Defines the core, shared attributes for a geographical area."""
    name: Optional[str] = None
    description: Optional[str] = None
    region: Optional[str] = None
    area: Optional[str] = None
    state: Optional[str] = None
    city: Optional[str] = None
    geo_area_code: Optional[int] = None

class GeoAreaCreate(GeoAreaBase):
    """Schema for creating a new geographical area."""
    name: str

class GeoAreaUpdate(GeoAreaBase):
    """Schema for updating a geographical area."""
    pass

class GeoAreaOut(BaseOut, GeoAreaBase):
    """Defines the standard API response for a geographical area."""
    pass

# from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field


# =========================
# BASE
# =========================
class ORMBase(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


# =========================
# STATE
# =========================
class StateBase(ORMBase):
    state_code: str
    state_name: str


class StateOut(StateBase):
    id: int
    cities: List["CityOut"] = []
    geographical_areas: List["GeographicalAreaOut"] = []


# =========================
# CITY
# =========================
class CityBase(ORMBase):
    city_code: str
    city_title: str
    district_code: Optional[str]
    state_id: int


class CityOut(CityBase):
    id: int
    geographical_areas: List["GeographicalAreaOut"] = []


# =========================
# GEOGRAPHICAL AREA
# =========================
class GeographicalAreaBase(ORMBase):
    region_name: str
    ga_area_name: str = Field(serialization_alias="name")
    ga_area_code: str
    state_id: int
    city_id: int
    isu_code: Optional[str]
    is_active: bool = True


class GeographicalAreaOut(GeographicalAreaBase):
    id: int
    areas: List["AreaOut"] = []
    pincodes: List["PincodeOut"] = []


class GeoAreaMinimalOut(ORMBase):
    """Lightweight geo area info for embedding inside other responses (e.g. ProjectOut)."""
    id: int
    ga_area_name: Optional[str] = None
    ga_area_code: Optional[str] = None
    region_name: Optional[str] = None


class GeographicalAreaDetailOut(GeographicalAreaOut):
    """
    Unified detail response that merges:
    - ``GeographicalArea`` (external ISU hierarchical record)
    - ``GeoArea`` master record (internal label, matched by same ``id``)
    - Resolved ``State.state_name`` and ``City.city_title``
    - Audit ``creator`` / ``updater`` user objects and timestamps

    Field mapping
    -------------
    GeoArea.name          -> name
    GeoArea.description   -> description
    GeoArea.region        -> region
    GeoArea.area          -> area
    GeoArea.state         -> state          (human-readable string)
    GeoArea.city          -> city           (human-readable string)
    GeoArea.geo_area_code -> geo_area_code  (int)
    State.state_name      -> state_name     (resolved from FK)
    City.city_title       -> city_title     (resolved from FK)
    SharedModel.creator   -> creator        (UserInfo)
    SharedModel.updater   -> updater        (UserInfo)
    """

    # Resolved from State / City relationships on GeographicalArea
    state_name: Optional[str] = None
    city_title: Optional[str] = None

    # Audit fields (SharedModel columns)
    created_date: Optional[datetime] = None
    updated_date: Optional[datetime] = None
    creator: Optional[UserInfo] = None
    updater: Optional[UserInfo] = None

    # Fields from the matched GeoArea master record
    description: Optional[str] = None
    region: Optional[str] = None    # GeoArea.region  (≈ region_name)
    area: Optional[str] = None      # GeoArea.area    (sub-region label)
    state: Optional[str] = None     # GeoArea.state   (string, e.g. "Maharashtra")
    city: Optional[str] = None      # GeoArea.city    (string, e.g. "Mumbai")
    geo_area_code: Optional[int] = None


# =========================
# AREA
# =========================
class AreaBase(ORMBase):
    geographical_area_id: int
    area_name: str
    area_code: str
    isu_code: Optional[str]
    cycle_start_day: Optional[int]
    cycle_no_of_months: Optional[int]
    is_active: bool = True


class AreaOut(AreaBase):
    id: int
    pincodes: List["PincodeOut"] = []


# =========================
# PINCODE
# =========================
class PincodeBase(ORMBase):
    geographical_area_id: int
    area_id: int
    pincode: str
    is_active: bool = True


class PincodeOut(PincodeBase):
    id: int


# =========================
# ISU AREA MAPPING
# =========================
class ISUAreaMappingBase(ORMBase):
    ga_area_code: str
    ga_area_name: str

    state_code: str
    state_name: str

    city_code: str
    city: str

    area_code: str
    area_name: str

    pincode: str
    is_gasified: bool = False
    is_active: bool = True


class ISUAreaMappingOut(ISUAreaMappingBase):
    id: int
