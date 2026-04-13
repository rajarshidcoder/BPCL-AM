from __future__ import annotations
from pydantic import BaseModel, EmailStr, ConfigDict, field_validator
from typing import Optional, List

from app.modules.common.base_schemas import BaseOut, UserInfo
from app.modules.geoarea.schemas import GeoAreaOut


class ProjectInContractor(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: Optional[int] = None
    project_id: Optional[str] = None
    project_name: Optional[str] = None


class SupervisorInContractor(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: Optional[int] = None
    supervisor_unique_id: Optional[str] = None
    full_name: Optional[str] = None


class ContractorBase(BaseModel):
    contractor_name: Optional[str] = None
    agency_name: Optional[str] = None
    mobile_number: Optional[str] = None
    address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    geo_area_id: Optional[int] = None


class ContractorUserCreate(BaseModel):
    email: EmailStr
    password: str


class ContractorCreate(ContractorBase):
    contractor_name: str
    agency_name: str
    mobile_number: str
    geo_area_id: int
    user: ContractorUserCreate


class ContractorUpdate(ContractorBase):
    pass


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


class ContractorOut(BaseOut, ContractorBase):
    contractor_unique_id: Optional[str] = None
    user_id: Optional[int] = None
    user: Optional[UserInfo] = None
    geo_area: Optional[str] = None

    @field_validator('geo_area', mode='before')
    @classmethod
    def extract_geo_area_name(cls, v):
        return _extract_ga_area_name(v)


class ContractorWithRelations(ContractorOut):
    projects: List[ProjectInContractor] = []
    supervisors: List[SupervisorInContractor] = []


class AssetType(BaseModel):
    asset_name: str


class ContractorListOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: Optional[int] = None
    contractor_unique_id: Optional[str] = None
    contractor_name: Optional[str] = None
    agency_name: Optional[str] = None
    mobile_number: Optional[str] = None

    user: Optional[UserInfo] = None
    geo_area: Optional[str] = None
    asset_types: List[str] = []

    @field_validator('geo_area', mode='before')
    @classmethod
    def extract_geo_area_name(cls, v):
        return _extract_ga_area_name(v)
