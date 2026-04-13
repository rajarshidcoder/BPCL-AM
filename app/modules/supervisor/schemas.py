from pydantic import EmailStr, ConfigDict, BaseModel, Field, field_validator
from typing import List, Optional, Any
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

class ContractorInSupervisor(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    contractor_name: Optional[str] = None

class ProjectInSupervisor(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: Optional[str] = None
    project_name: Optional[str] = None

class SupervisorBase(BaseModel):
    full_name: Optional[str] = None
    mobile_number: Optional[str] = None
    contractor_id: Optional[int] = None
    geo_area_id: Optional[int] = None
    status_id: Optional[int] = None # Onboarding status


class SupervisorCreate(SupervisorBase):
    full_name: str
    email: EmailStr # Needed to create the user
    password: str # Needed to create the user
    mobile_number: str
    geo_area_id: int
    # contractor_id: Optional[int] = None

class SupervisorUpdate(SupervisorBase):
    pass

class SupervisorOut(BaseOut, SupervisorBase):
    supervisor_unique_id: str
    contractor: Optional[ContractorInSupervisor] = None
    geo_area: Optional[str] = None
    status: Optional[StatusOut] = None
    user: Optional[UserInfo] = None

    @field_validator('geo_area', mode='before')
    @classmethod
    def extract_geo_area_name(cls, v):
        return _extract_ga_area_name(v)



class SupervisorWithProjects(SupervisorOut):
    projects: List[ProjectInSupervisor] = []


class AssetType(BaseModel):
    """A minimal schema to represent the asset tags in the list."""
    asset_name: str


class SupervisorListOut(BaseModel):
    """
    A minimal, clean schema for the 'Assign Supervisor' modal.
    It matches the Figma UI exactly.
    """
    model_config = ConfigDict(from_attributes=True)

    # Core fields for the list
    id: int
    supervisor_unique_id: str
    full_name: str
    mobile_number: str
    geo_area: Optional[str] = None  # Extracted name only for list view
    agency_name: Optional[str] = None
    # To get the email, we include the linked user
    user: Optional[UserInfo] = None

    # This will hold the "Asset Types" tags (DRS, Steel Pipeline, etc.)
    # Note: We will compute this in the service layer.
    asset_types: List[str] = []


    @field_validator('geo_area', mode='before')
    @classmethod
    def extract_geo_area_name(cls, v):
        return _extract_ga_area_name(v)
