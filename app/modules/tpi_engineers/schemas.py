from __future__ import annotations
from pydantic import BaseModel, EmailStr, ConfigDict, field_validator
from typing import Optional, List

from app.modules.common.base_schemas import BaseOut, UserInfo
from app.modules.geoarea.schemas import GeoAreaOut
from app.modules.status.schemas import StatusOut


def _extract_ga_area_name(v):
    if v is None:
        return None
    if isinstance(v, str):
        return v
    if hasattr(v, 'ga_area_name'):
        return v.ga_area_name
    if isinstance(v, dict):
        return v.get('ga_area_name')
    return None

class ProjectInTpi(BaseModel):
    """A minimal Project representation for embedding in TPI responses."""
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: Optional[str] = None
    project_name: Optional[str] = None

class TpiBase(BaseModel):
    """Defines the core, modifiable fields for a TPI profile."""
    engineer_name: Optional[str] = None
    mobile_number: Optional[str] = None
    geo_area_id: Optional[int] = None

    agency_name: Optional[str] = None

class TpiUserCreate(BaseModel):
    """A dedicated schema for creating the associated user account credentials."""
    email: EmailStr
    password: str

class TpiEngineerCreate(TpiBase):
    """Schema for creating a new TPI, nesting user details for a single API call."""
    engineer_name: str
    mobile_number: str
    geo_area_id: int
    agency_name: str
    user: TpiUserCreate

class TpiEngineerUpdate(TpiBase):
    """Schema for updating a TPI's profile, where all fields are optional."""
    pass

class TpiEngineerOut(BaseOut, TpiBase):
    """The standard API response for a TPI, including nested objects."""
    user_id: Optional[int] = None
    geo_area: Optional[str] = None
    tpi_unique_id: str
    user: Optional[UserInfo] = None

    @field_validator('geo_area', mode='before')
    @classmethod
    def extract_geo_area_name(cls, v):
        return _extract_ga_area_name(v)

class TpiEngineerWithRelations(TpiEngineerOut):
    """An extended API response that includes a list of projects assigned to the TPI."""
    projects: List[ProjectInTpi] = []


class TpiEngineerListOut(BaseModel):
    """
    A minimal schema for the 'Assign TPI' modal, matching the Figma UI.
    """
    model_config = ConfigDict(from_attributes=True)

    # Core fields for the list view
    id: int
    tpi_unique_id: str
    engineer_name: str
    mobile_number: str
    agency_name: str

    # To get the email and geographical area
    user: Optional[UserInfo] = None
    geo_area: Optional[str] = None
    asset_types: List[str] = []

    @field_validator('geo_area', mode='before')
    @classmethod
    def extract_geo_area_name(cls, v):
        return _extract_ga_area_name(v)