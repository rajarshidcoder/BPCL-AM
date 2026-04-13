"""Pydantic schemas for Authentication, defining data contracts for tokens and login."""

from datetime import datetime
from pydantic import BaseModel, EmailStr, ConfigDict, Field

from app.modules.users.schemas import UserRead
from app.core.enums import UserRole


class Token(BaseModel):
    """Defines the API response model for a successful login."""
    access_token: str
    refresh_token: str | None = None
    token_type: str = "bearer"

class TokenPayload(BaseModel):
    """Defines the expected data structure within the JWT payload."""
    # 'sub' is the standard JWT claim for the subject (user ID).
    sub: int

class LoginRequest(BaseModel):
    """Defines the request body for the /token (login) endpoint."""
    # The `username` field is standard for OAuth2PasswordRequestForm,
    # and EmailStr ensures it's a valid email format.
    username: EmailStr
    password: str

class LoginResponse(BaseModel):
    """
    The combined response for a successful login.
    This provides the frontend with both the authentication token and the user's
    profile in a single, efficient API call.
    """
    token: Token
    user: UserRead

class UserAuthOut(BaseModel):
    """Minimal user payload for auth responses to avoid ORM lazy loads."""
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: int
    admin_id: int | None = None
    email: EmailStr | None = None
    full_name: str | None = None
    role: UserRole | None = None
    is_active: int | None = None
    created_date: datetime | None = None
    updated_date: datetime | None = None
    creator: int | None = Field(None, alias="created_by")
    updater: int | None = Field(None, alias="updated_by")

class ClientLoginRequest(BaseModel):
    """The pre-encrypted payload from our frontend for Step 1."""
    username: EmailStr
    password: str
    encryptedAESKey: str
    encryptedIV: str

class ClientVerifyOTPRequest(BaseModel):
    """The payload for Step 2."""
    username: EmailStr
    otp: str

class LogoutEmailRequest(BaseModel):
    """Request schema for logout by email."""
    email: EmailStr

class RefreshTokenRequest(BaseModel):
    """Request schema for refresh token endpoint."""
    refresh_token: str

class RefreshTokenResponse(BaseModel):
    """Response schema for refresh token endpoint."""
    access_token: str
    refresh_token: str
    token_type: str = "bearer"

class ClientLoginSuccessResponse(BaseModel):
    """The final response we send to our frontend, matching your existing format."""
    # png_token: str
    token: Token
    user: UserAuthOut

class ClientPersonaRole(BaseModel):
    """Parses the nested 'persona_role' object."""
    role_name: str

class ClientUser(BaseModel):
    """
    Parses the 'user' object from the client's API response.
    We only define the fields we actually care about.
    """
    admin_id: int
    user_role: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    email: EmailStr | None = None
    is_active: bool | None = None
    # We can add other fields here if we ever need them.
    
    class Config:
        extra = "allow"  # Allow extra fields from client API that we don't use

class ClientResponseData(BaseModel):
    """Parses the nested 'data' object which contains the user and token."""
    user: ClientUser
    token: str
    refresh_token: str

class ClientFullResponse(BaseModel):
    """
    The top-level model that represents the entire JSON response from the client's API.
    """
    status: str
    statusCode: int
    data: ClientResponseData
    message: str

class PNGLoginRequest(BaseModel):
    encryptedData: str = Field(..., min_length=1)
    encryptedAESKey: str = Field(..., min_length=1)
    encryptedIV: str = Field(..., min_length=1)