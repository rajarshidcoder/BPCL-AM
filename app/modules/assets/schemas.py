from __future__ import annotations
from pydantic import BaseModel, ConfigDict
from typing import Optional, List

from app.modules.common.base_schemas import BaseOut, StatusInfo

from pydantic import BaseModel, ConfigDict, model_validator
from typing import Optional, List, Dict
 
from app.modules.common.base_schemas import BaseOut, StatusInfo
from app.modules.comments.schemas import CommentOut
 
class AssetBase(BaseModel):
    """Defines the core, shared attributes for an asset."""
    asset_name: Optional[str] = None
    asset_description: Optional[str] = None
    lat: Optional[str] = None
    long: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    pincode: Optional[str] = None
    status_id: Optional[int] = None
 
class AssetCreate(AssetBase):
    """Schema for creating a new asset. Name is mandatory."""
    asset_name: str
    activity_weightage: Dict[str, float] = {}
 
 
class AssetWeightUpdate(BaseModel):
    """
    Strict validation to ensure weights always equal 100%.
    Accepts weights fields directly at root level.
    """
    install_drs: Optional[float] = None
    equipment: Optional[float] = None
    pneumatic_test: Optional[float] = None
    nitrogen_purging: Optional[float] = None
    commissioning: Optional[float] = None
    remarks: Optional[str] = None

    @model_validator(mode='after')
    def check_sum_100(self):
        # Collect all weight fields
        weights = {
            'install_drs': self.install_drs,
            'equipment': self.equipment,
            'pneumatic_test': self.pneumatic_test,
            'nitrogen_purging': self.nitrogen_purging,
            'commissioning': self.commissioning,
        }
        # Remove None values
        weights = {k: v for k, v in weights.items() if v is not None}
        
        total = sum(weights.values())
        if total != 100:
            raise ValueError(f"Total percentage must be exactly 100%. Current total: {total}%")
        return self
class AssetUpdate(AssetBase):
    """Schema for updating an asset. All fields are optional."""
    pass
 
class ProjectInAsset(BaseModel):
    """A minimal representation of a Project for nesting in Asset responses."""
    model_config = ConfigDict(from_attributes=True)
 
    id: int
    project_id: Optional[str] = None
    project_name: Optional[str] = None
 
class AssetOut(BaseOut, AssetBase):
    """Defines the standard API response for an asset, including its status."""
    status: Optional[StatusInfo] = None
    comments: Optional[List[CommentOut]] = []
    last_remark: Optional[str] = None
    activity_weightage: Dict[str, float] = {}
    
 
class AssetWithProjects(AssetOut):
    """An extended API response that includes a list of projects associated with the asset."""
    projects: List[ProjectInAsset] = []