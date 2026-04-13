from pydantic import BaseModel, ConfigDict, Field
from typing import Any, List, Optional, Union, Dict
from datetime import date
from app.core.enums import InstallDRSSubActivity
from app.modules.common.base_schemas import BaseOut, StatusInfo
from app.modules.comments.schemas import CommentOut # Import the comment schema
from app.modules.documents.schemas import DocumentOut

class InstallDRSBase(BaseModel):
    installation_date: Optional[date] = None
    sub_activity_type: Optional[InstallDRSSubActivity] = None
    # Added the checkbox from Figma
    is_marked_completed: bool = False
    image_keys: Union[Dict[str, List[str]], List[Any], None] = Field(default_factory=dict)
    report_keys: Union[Dict[str, List[str]], List[Any], None] = Field(default_factory=dict)
class InstallDRSCreate(InstallDRSBase):
    site_id: int
    sub_activity_type: InstallDRSSubActivity

class InstallDRSUpdate(InstallDRSBase):
    is_final_submit: bool = False
    remarks: Optional[str] = None

class InstallDRSOut(BaseOut, InstallDRSBase):
    model_config = ConfigDict(from_attributes=True)
    site_id: int
    status: Optional[StatusInfo] = None
    last_remark: Optional[str] = None
    remarks: Optional[str] = None  # Role-filtered remark for current user
    # This is how the frontend gets the history!
    # We will tell the Service to fetch these comments.
    comments: Optional[List[CommentOut]] = []
    # Full document objects instead of just keys
    image_documents: List[DocumentOut] = {}
    report_documents: List[DocumentOut] = {}