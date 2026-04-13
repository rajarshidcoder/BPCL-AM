from __future__ import annotations
from pydantic import BaseModel, ConfigDict, computed_field
from typing import Optional
from app.modules.common.base_schemas import BaseOut

class DocumentBase(BaseModel):
    """Core file metadata."""
    file_name: str
    file_type: str

class DocumentCreate(DocumentBase):
    """Payload for internal database persistence."""
    file_key: str
    file_size: int

class DocumentUpdate(BaseModel):
    """Payload for linking files to owners."""
    owner_type: str
    owner_id: int

# class DocumentOut(BaseOut, DocumentBase):
#     """API response including the internal proxy download URL."""
#     model_config = ConfigDict(from_attributes=True)
#     file_key: str
#     file_size: int
#     file_url: Optional[str] = None # Calculated in the router
class DocumentOut(BaseOut):
    model_config = ConfigDict(from_attributes=True)

    id: int
    file_name: str
    file_type: Optional[str] = None
    file_size: Optional[int] = None
    file_key: Optional[str] = None
    is_viewed: Optional[bool] = False

    @computed_field
    @property
    def file_url(self) -> str:
        """Dynamically generates the secure download URL."""
        return f"/api/documents/download/{self.id}"

class SASUrlRequest(BaseModel):
    """Request schema for SAS URL generation."""
    file_key: str
    expiry_minutes: Optional[int] = 60

class SASUrlResponse(BaseModel):
    """Response schema with SAS URL and metadata."""
    sas_url: str
    file_key: str
    expires_in_minutes: int
    file_name: Optional[str] = None

class UploadSASRequest(BaseModel):
    """Request schema for upload SAS URL generation."""
    filename: str
    project_id: str
    site_id: Optional[str] = None
    doc_type: str = "common"
    expiry_minutes: Optional[int] = 60
