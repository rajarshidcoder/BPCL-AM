from __future__ import annotations
from typing import List, Optional, Union, Dict, Any
from datetime import date
from pydantic import BaseModel, ConfigDict, Field

from app.core.enums import DRSActivityType
from app.modules.common.base_schemas import BaseOut, StatusInfo
from app.modules.documents.schemas import DocumentOut

# --- Participant Schemas ---
class ParticipantBase(BaseModel):
    participant_name: str

class ParticipantCreate(ParticipantBase):
    pass

class ParticipantOut(ParticipantBase):
    model_config = ConfigDict(from_attributes=True)
    id: int

# --- Toolbox Talk Schemas ---
class ToolboxTalkBase(BaseModel):
    # Match the UI exactly
    talk_date: Optional[date] = None # <--- ADDED: For the Date Picker in UI
    activity_type: Optional[str] = None
    work_permit_no: Optional[str] = None
    activity_details: Optional[str] = None
    hazard_description: Optional[str] = None
    control_measures: Optional[str] = None
    media_keys: Union[Dict[str, List[str]], List[Any], None] = {}
class ToolboxTalkCreate(ToolboxTalkBase):
    # Fields required at start
    talk_date: date
    activity_type: str
    site_id: int
    participants: List[ParticipantCreate] = []

class ToolboxTalkUpdate(ToolboxTalkBase):
    """
    Used for both 'Save as Draft' and 'Next'.
    is_final_submit=True will be used by the service to change status from Draft to Active.
    """
    is_final_submit: bool = False
    participants: Optional[List[ParticipantCreate]] = None

class ToolboxTalkOut(BaseOut, ToolboxTalkBase):
    model_config = ConfigDict(from_attributes=True)
    site_id: int
    status: Optional[StatusInfo] = None
    participants: List[ParticipantOut] = Field(default_factory=list)
    media_documents: Dict[str, List[DocumentOut]] = Field(default_factory=dict)
    # participants: List[ParticipantOut] = {}
    # media_documents: List[DocumentOut] = {}  # Full document objects instead of just keys