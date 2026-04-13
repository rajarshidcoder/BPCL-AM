from __future__ import annotations
from pydantic import BaseModel
from typing import Optional
from app.modules.common.base_schemas import BaseOut, UserInfo


class CommentBase(BaseModel):
    """Defines the core, shared attributes for a comment."""
    text: Optional[str] = None

class CommentCreate(CommentBase):
    """Schema for creating a new comment."""
    text: str
    owner_type: str
    owner_id: int

class CommentUpdate(CommentBase):
    """Schema for updating a comment's text."""
    text: str

# class CommentOut(BaseOut, CommentBase):
#     """Defines the standard API response for a comment."""
#     owner_type: str
#     owner_id: int
class UserInfoWithRole(UserInfo):
    """Extends the basic user info to include the specific Role ID (CON-001, SUP-004)."""
    role_unique_id: Optional[str] = None # This is what the UI needs

class CommentOut(BaseOut, CommentBase):
    owner_type: str
    owner_id: int
    # Override the default 'creator' field to include the Role ID
    creator: Optional[UserInfoWithRole] = None