from pydantic import BaseModel, ConfigDict
from typing import Optional

from app.modules.common.base_schemas import BaseOut

class StatusBase(BaseModel):
    """Defines the core, shared attributes for a status."""
    status_name: Optional[str] = None
    status_description: Optional[str] = None
    is_active: Optional[int] = 1

class StatusCreate(StatusBase):
    """
    Schema for creating a new status. It does NOT include 'created_by'.
    The 'created_by' will be supplied by the service layer from the current user's token.
    """
    status_name: str

class StatusUpdate(StatusBase):
    """
    Schema for updating a status. It does NOT include 'updated_by'.
    The 'updated_by' will be supplied by the service layer.
    """
    pass

class StatusOut(BaseOut, StatusBase):
    """
    Defines the standard API response for a status, inheriting all audit fields
    (id, created_at, created_by, etc.) from the BaseOut schema.
    """
    pass