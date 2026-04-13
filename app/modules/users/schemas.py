from typing import Optional
from pydantic import BaseModel, EmailStr

from app.core.enums import UserRole
from app.modules.common.base_schemas import BaseOut

class UserBase(BaseModel):
    """Defines the core, shared attributes of a user."""
    email: Optional[EmailStr] = None
    full_name: Optional[str] = None


class UserCreate(UserBase):
    """Schema for creating a new user, with mandatory fields for a new account."""
    email: EmailStr
    password: str
    role: UserRole
    # is_active default is handled in DB or model, but we can allow it here if needed for create.
    # Usually create allows role/is_active for admins.
    
class UserAdminUpdate(UserBase):
    """Schema for ADMINs to update users, including restricted fields."""
    password: Optional[str] = None
    role: Optional[UserRole] = None
    is_active: Optional[int] = None

class UserUpdate(UserBase):
    """Schema for updating a user's profile. All fields are optional."""
    password: Optional[str] = None

class UserRead(BaseOut, UserBase):
    """
    Defines the standard API response for a user, inheriting audit fields.
    Crucially, it does not include the password.
    """
    role: Optional[UserRole] = None
    is_active: Optional[int] = None
    pass # All fields are inherited from BaseOut and UserBase.