from __future__ import annotations
from pydantic import BaseModel, ConfigDict, Field
from typing import Any, List, Optional, Union, Dict
from datetime import date
from app.modules.common.base_schemas import BaseOut, StatusInfo
from app.modules.comments.schemas import CommentOut
from app.modules.documents.schemas import DocumentOut

class PneumaticTestBase(BaseModel):
    activity_date: Optional[date] = None
    holding_pressure: float  = 0.0
    holding_time: float = 0.0
    media_keys: Union[Dict[str, List[str]], List[Any], None] = Field(default_factory=dict)
    oem_vendor_radio: bool = False
    oem_vendor_name: Optional[str] = None
    model_config = ConfigDict(extra="forbid")

class PneumaticTestCreate(PneumaticTestBase):
    site_id: int

class PneumaticTestUpdate(PneumaticTestBase):
    is_final_submit: bool = False
    remarks: Optional[str] = None

class PneumaticTestOut(BaseOut, PneumaticTestBase):
    model_config = ConfigDict(from_attributes=True)
    site_id: int
    status: Optional[StatusInfo] = None
    comments: Optional[List[CommentOut]] = []
    last_remark: Optional[str] = None
    remarks: Optional[str] = None  # Role-filtered remark for current user
    media_documents: List[DocumentOut] = {}  # Full document objects instead of just keys