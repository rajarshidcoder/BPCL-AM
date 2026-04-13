from __future__ import annotations
from pydantic import BaseModel, ConfigDict, Field
from typing import List, Optional, Union, Dict, Any
from datetime import date
from app.modules.common.base_schemas import BaseOut, StatusInfo
from app.modules.comments.schemas import CommentOut
from app.modules.documents.schemas import DocumentOut

class NitrogenPurgingBase(BaseModel):
    activity_date: Optional[date] = None
    report_keys: Union[Dict[str, List[str]], List[Any], None] = Field(default_factory=dict)
    image_keys: Union[Dict[str, List[str]], List[Any], None] = Field(default_factory=dict)
    regulator_operating_successfully: bool = False
    no_leakage: bool = False
    oem_vendor_radio: bool = False
    oem_vendor_name: Optional[str] = None
    model_config = ConfigDict(extra="forbid")

class NitrogenPurgingUpdate(NitrogenPurgingBase):
    is_final_submit: bool = False
    remarks: Optional[str] = None

class NitrogenPurgingOut(BaseOut, NitrogenPurgingBase):
    model_config = ConfigDict(from_attributes=True)
    site_id: int
    status: Optional[StatusInfo] = None
    comments: Optional[List[CommentOut]] = []
    last_remark: Optional[str] = None
    remarks: Optional[str] = None  # Role-filtered remark for current user
    image_documents: List[DocumentOut] = {}  # Full document objects for images
    report_documents: List[DocumentOut] = {}  # Full document objects for reports