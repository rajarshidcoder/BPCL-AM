from __future__ import annotations
from decimal import Decimal
from pydantic import BaseModel, ConfigDict
from typing import Optional, List
from datetime import datetime

from app.modules.common.base_schemas import BaseOut, StatusInfo, UserInfo


class AssetInfo(BaseModel):
    """A minimal representation of an Asset for nested responses."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    asset_name: Optional[str] = None


class TpiEngineerInfo(BaseModel):
    """A minimal representation of a TPI Engineer for nested responses."""
    model_config = ConfigDict(from_attributes=True)

    id: int
    engineer_name: Optional[str] = None
    mobile_number: Optional[str] = None


class MaterialConsumptionBase(BaseModel):
    """Base attributes for material consumption."""
    start_date: datetime
    end_date: datetime
    tpi_id: Optional[int] = None
    asset_type_id: Optional[int] = None
    material_name: str
    quantity: Decimal
    uom: str
    status_id: Optional[int] = None
    remarks: Optional[str] = None
    bulk_upload: bool = False


class MaterialConsumptionCreate(MaterialConsumptionBase):
    """Schema for creating a single material consumption record."""
    pass


class MaterialDetail(BaseModel):
    """Schema for individual material detail in bulk creation."""
    material_name: str
    quantity: Decimal
    uom: str


class MaterialConsumptionBulk(BaseModel):
    """Schema for creating multiple material consumption records at once."""
    start_date: datetime
    end_date: datetime
    tpi_id: int
    asset_type_id: int
    material_details: List[MaterialDetail]
    remarks: Optional[str] = None
    bulk_upload: bool = True


class MaterialConsumptionUpdate(BaseModel):
    """Schema for updating a material consumption record."""
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    tpi_id: Optional[int] = None
    asset_type_id: Optional[int] = None
    material_name: Optional[str] = None
    quantity: Optional[float] = None
    uom: Optional[str] = None
    status_id: Optional[int] = None
    remarks: Optional[str] = None


class MaterialConsumptionOut(BaseOut, MaterialConsumptionBase):
    """Standard API response for a material consumption record."""
    tpi_engineer: Optional[TpiEngineerInfo] = None
    asset_type: Optional[AssetInfo] = None
    status: Optional[StatusInfo] = None


class MaterialConsumptionBulkResponse(BaseModel):
    """Response after bulk creation of material consumption records."""
    model_config = ConfigDict(from_attributes=True)

    records: List[MaterialConsumptionOut]
    count: int

class MaterialConsumptionBulkApproveReject(BaseModel):
    ids: List[int]
    approve: bool = True
    remarks: Optional[str] = None