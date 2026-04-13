
from sqlalchemy import Column, Integer, ForeignKey, String, DateTime, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.core.database import Base

class RefreshToken(Base):
    """
    Stores refresh tokens for token rotation and revocation.
    Each refresh token is single-use and rotated on each refresh request.
    """
    __tablename__ = "refresh_tokens"

    id = Column(Integer, primary_key=True, index=True)
    token = Column(String(500), unique=True, index=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    revoked = Column(Boolean, default=False, nullable=False)
    revoked_at = Column(DateTime(timezone=True), nullable=True)

    # Relationship to user
    user = relationship("User", back_populates="refresh_tokens")

class TokenBlacklist(Base):
    """
    Stores invalidated JWT tokens (via their unique JTI identifier) to prevent reuse after logout.
    """
    __tablename__ = "token_blacklist"

    id = Column(Integer, primary_key=True, index=True)
    jti = Column(String(36), unique=True, index=True, nullable=False)
    blacklisted_on = Column(DateTime(timezone=True), server_default=func.now())

class UsedOTP(Base):
    """
    Stores used OTP hashes to prevent replay attacks on login.
    """
    __tablename__ = "used_otps"
    
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String, index=True, nullable=False)
    otp_hash = Column(String, index=True, nullable=False)
    used_at = Column(DateTime(timezone=True), server_default=func.now())
