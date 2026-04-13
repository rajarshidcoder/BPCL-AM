"""Authentication service for user credential verification and token validation."""

import httpx
import json
import logging
import time as time_module
from datetime import datetime, timedelta, timezone
from typing import Tuple, Dict, Any

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials, OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import ProgrammingError
from sqlalchemy import select, update
from jose import JWTError, jwt
from pydantic import ValidationError

from app.core import security
from app.core.config import settings
from app.core.database import get_db
from app.core.permission import ROLE_PERMISSIONS
from app.modules.users.models import User
from app.modules.users.service import user_service
from app.modules.utils.png_client import png_client
from app.modules.utils.png_encrypt import encrypt_password
from .schemas import TokenPayload, ClientVerifyOTPRequest, ClientLoginRequest, ClientFullResponse
from .models import RefreshToken, TokenBlacklist
from ...core.redis import get_redis

logger = logging.getLogger(__name__)
bearer_scheme = HTTPBearer(description="JWT Bearer token")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/token", description="OAuth2 password flow")






def _is_missing_refresh_tokens_table(exc: Exception) -> bool:
    """Check if exception is due to missing refresh_tokens table."""
    orig = getattr(exc, "orig", None)
    if getattr(orig, "__class__", None) is not None:
        if orig.__class__.__name__ == "UndefinedTableError":
            return True
    return 'relation "refresh_tokens" does not exist' in str(exc)


async def authenticate_user(db: AsyncSession, email: str, password: str) -> User:
    """Verify user credentials against database."""
    try:
        user = await user_service.get_by_email(db=db, email=email)
        if not user or not security.verify_password(password, user.hashed_password) or not user.is_active:
            logger.warning(f"Failed login attempt for email: {email}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect username or password",
                headers={"WWW-Authenticate": "Bearer"},
            )
        logger.info(f"User authenticated successfully: {email}")
        return user
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error authenticating user {email}: {str(e)}", exc_info=True)
        raise e


async def get_current_user(
    db: AsyncSession = Depends(get_db),
    bearer_credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    oauth2_token: str | None = Depends(oauth2_scheme)
) -> User:
    """
    Decode JWT token and fetch authenticated user from database.
    Supports both Bearer token (via Authorization header) and OAuth2 token (via tokenUrl).
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    # Extract token from either Bearer credentials or OAuth2 token
    token = None
    if bearer_credentials:
        token = bearer_credentials.credentials
    elif oauth2_token:
        token = oauth2_token
    
    if not token:
        raise credentials_exception
    
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        token_data = TokenPayload(**payload)  # Pydantic handles str→int for sub
    except (JWTError, ValidationError):
        raise credentials_exception

    user = await user_service.get(db, pk_id=token_data.sub)
    if user is None:
        raise credentials_exception
    return user
# async def get_current_user(
#     db: AsyncSession = Depends(get_db),
#     token: str = Depends(oauth2_scheme)
# ) -> User:
#     """
#     Validate PNG token via PNG server + auto-provision local user.
#     """
#
#     logger.warning(" get_current_user CALLED")
#     logger.warning("Incoming token length: %s", len(token))
#     logger.warning(
#         "Token preview: %s...%s",
#         token[:10],
#         token[-10:] if len(token) > 20 else token
#     )
#
#     verify_url = f"{settings.PNG_AUTH_BASE_URL}/auth-verify"
#     logger.warning("PNG verify URL: %s", verify_url)
#
#     # 1️ Verify token with PNG
#     try:
#         async with httpx.AsyncClient(timeout=5.0) as client:
#             resp = await client.post(
#                 verify_url,
#                 headers={
#                     "Authorization": f"Bearer {token}",
#                     "Accept": "application/json"
#                 }
#             )
#
#         logger.warning("PNG verify status: %s", resp.status_code)
#         logger.warning("PNG verify response: %s", resp.text)
#
#         if resp.status_code != 200:
#             raise HTTPException(
#                 status_code=401,
#                 detail=f"Invalid or expired PNG token → {resp.text}"
#             )
#
#     except httpx.RequestError as e:
#         logger.error("PNG verify connection error: %s", str(e), exc_info=True)
#         raise HTTPException(
#             status_code=503,
#             detail="PNG verification service unavailable"
#         )
#
#     # Decode claims (safe after PNG verification)
#     try:
#         payload = jwt.get_unverified_claims(token)
#         logger.warning("Decoded payload: %s", payload)
#     except Exception as e:
#         logger.error("JWT decode failed: %s", str(e))
#         raise HTTPException(
#             status_code=401,
#             detail="Invalid PNG token format"
#         )
#
#     email = payload.get("email")
#     admin_id = payload.get("admin_id")
#
#     logger.warning("Extracted email: %s", email)
#     logger.warning("Extracted admin_id: %s", admin_id)
#
#     if not email:
#         raise HTTPException(
#             status_code=401,
#             detail="PNG token missing email"
#         )
#
#     # 3Get or create local user
#     user = await user_service.get_by_email(db, email=email)
#
#     if user:
#         logger.warning("User found locally → id=%s", user.id)
#     else:
#         logger.warning("User not found → provisioning new user")
#
#         user = await user_service.get_or_create_by_external_data(
#             db=db,
#             external_user_data={
#                 "email": email,
#                 "admin_id": admin_id,
#                 "first_name": payload.get("first_name"),
#                 "last_name": payload.get("last_name"),
#                 "user_role": payload.get("user_role"),
#                 "mobile": payload.get("mobile", ""),
#                 "is_active": payload.get("is_active", True),
#             }
#         )
#         logger.warning("New user created → id=%s", user.id)
#
#     logger.warning(" get_current_user SUCCESS")
#
#     return user
async def get_current_active_user(
    current_user: User = Depends(get_current_user)
) -> User:
    """Ensure user is active."""
    if not current_user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Inactive user")
    return current_user


def require_permission(permission: str):
    """Check for specific permission based on user role."""
    async def permission_checker(
        current_user: User = Depends(get_current_active_user)
    ) -> User:
        user_role = current_user.role.name if current_user.role else None
        user_permissions = ROLE_PERMISSIONS.get(user_role, set())
        if permission not in user_permissions:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Operation not permitted. Requires permission: '{permission}'",
            )
        return current_user
    return permission_checker


async def initiate_client_login(encrypted_payload: ClientLoginRequest) -> None:
    """Proxy encrypted login request to client API to trigger OTP."""
    async with httpx.AsyncClient() as client:
        try:
            response = await client.post(settings.CLIENT_LOGIN_URL, json=encrypted_payload.model_dump())
            response.raise_for_status()
            if response.json().get("status") != "success":
                raise HTTPException(status_code=401, detail="Invalid credentials via client API.")
            return response.json()
        except Exception as e:
            logger.error(f"Error initiating client login: {str(e)}", exc_info=True)
            raise HTTPException(status_code=503, detail=f"Client authentication service is unavailable: {str(e)}.")

#
# async def verify_client_otp_and_provision_user(
#     db: AsyncSession,
#     otp_request: ClientVerifyOTPRequest
# ) -> tuple[str, User]:
#     """Verify OTP with external client API and provision user in local database."""
#     async with httpx.AsyncClient() as client:
#         try:
#             response = await client.post(
#                 settings.CLIENT_VERIFY_OTP_URL,
#                 json=otp_request.model_dump()
#             )
#
#             if response.status_code != 200:
#                 if response.status_code == 409:
#                     raise HTTPException(status_code=409, detail=f"User already logged in: {response.text}")
#                 logger.error(f"External API Error [{response.status_code}]: {response.text}")
#                 raise HTTPException(status_code=401, detail=f"OTP verification failed: {response.text}")
#
#             response.raise_for_status()
#             client_response = ClientFullResponse(**response.json())
#
#             if client_response.status != "success":
#                 raise HTTPException(status_code=401, detail="Invalid OTP or username")
#
#             logger.info(f"PNG Token received for user: {otp_request.username}")
#
#             external_user_data = client_response.data.user.model_dump()
#             external_user_data["email"] = otp_request.username
#
#             local_user = await user_service.get_or_create_by_external_data(
#                 db=db,
#                 external_user_data=external_user_data
#             )
#
#             #  Always str(user.id) for sub
#             access_token = security.create_access_token(subject=str(local_user.id))
#             logger.info(f"User authenticated successfully: {otp_request.username}")
#             return access_token, local_user
#
#         except HTTPException:
#             raise
#         except ValidationError as e:
#             logger.error(f"Client API response structure mismatch: {e}", exc_info=True)
#             raise HTTPException(status_code=502, detail="Invalid response from authentication provider")
#         except Exception as e:
#             logger.error(f"Error verifying client OTP: {str(e)}", exc_info=True)
#             raise HTTPException(status_code=503, detail="Client OTP verification service unavailable")

async def verify_client_otp_and_provision_user(
    db: AsyncSession,
    otp_request: ClientVerifyOTPRequest
) -> tuple[str, str, User]:
    """
    Verify OTP with external client API and provision user in local database.
    Uses external access + refresh tokens directly.
    """

    async with httpx.AsyncClient() as client:
        try:
            response = await client.post(
                settings.CLIENT_VERIFY_OTP_URL,
                json=otp_request.model_dump()
            )

            if response.status_code != 200:
                raise HTTPException(
                    status_code=401,
                    detail=f"OTP verification failed: {response.text}"
                )

            client_response = ClientFullResponse(**response.json())

            if client_response.status != "success":
                raise HTTPException(
                    status_code=401,
                    detail="Invalid OTP or username"
                )

            # 🔥 Extract external tokens
            external_access_token = client_response.data.token
            external_refresh_token = client_response.data.refresh_token

            if not external_access_token or not external_refresh_token:
                raise HTTPException(
                    status_code=401,
                    detail="Authentication provider did not return valid tokens"
                )

            # 🔹 Sync / provision user locally
            external_user_data = client_response.data.user.model_dump()
            external_user_data["email"] = otp_request.username

            local_user = await user_service.get_or_create_by_external_data(
                db=db,
                external_user_data=external_user_data
            )

            logger.info("External OTP verified successfully for %s", otp_request.username)

            return external_access_token, external_refresh_token, local_user

        except HTTPException:
            raise
        except Exception as e:
            logger.error("Error verifying client OTP: %s", str(e), exc_info=True)
            raise HTTPException(
                status_code=503,
                detail="Client OTP verification service unavailable"
            )
async def authenticate_with_png(
    db: AsyncSession,
    encrypted_data: str,
    encrypted_aes_key: str,
    encrypted_iv: str
) -> dict:
    """
    Authenticate via PNG API.
    Uses PNG tokens directly.
    """

    logger.info("PNG authentication started (PNG token mode)")

    try:
        # 🔹 Call PNG
        png_response = await png_client.generate_token(
            encrypted_data=encrypted_data,
            encrypted_aes_key=encrypted_aes_key,
            encrypted_iv=encrypted_iv,
            platform="Asset"
        )

        data = png_response.get("data") or {}

        png_access_token = data.get("token")
        png_refresh_token = data.get("refresh_token")
        png_user = data.get("user")

        if not png_access_token or not png_refresh_token or not png_user:
            logger.error("PNG response invalid: %s", data)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="PNG authentication failed"
            )

        logger.info(
            "PNG login success → access_len=%s refresh_len=%s",
            len(png_access_token),
            len(png_refresh_token)
        )

        # 🔹 Sync / Provision local user
        external_user_data = {
            "email": png_user.get("email"),
            "admin_id": png_user.get("admin_id"),
            "first_name": png_user.get("first_name"),
            "last_name": png_user.get("last_name"),
            "user_role": png_user.get("user_role"),
            "mobile": png_user.get("mobile", ""),
            "is_active": png_user.get("is_active", True),
        }

        local_user = await user_service.get_or_create_by_external_data(
            db=db,
            external_user_data=external_user_data
        )

        logger.info("Local user synced → user_id=%s", local_user.id)

        return {
            "access_token": png_access_token,
            "refresh_token": png_refresh_token,
            "user": local_user
        }

    except HTTPException:
        raise

    except Exception:
        logger.exception("PNG authentication failure")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PNG authentication service unavailable"
        )
async def refresh_png_token(refresh_token: str) -> dict:
    """Refresh PNG token with detailed debugging."""

    refresh_token = refresh_token.strip()

    url = f"{settings.PNG_AUTH_BASE_URL}/refresh-token"

    logger.info(" PNG REFRESH STARTED")
    logger.info("Refresh URL: %s", url)
    logger.info("Refresh token length: %s", len(refresh_token))
    logger.info(
        "Refresh token preview: %s...%s",
        refresh_token[:10],
        refresh_token[-10:] if len(refresh_token) > 20 else refresh_token
    )

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                url,
                headers={
                    "Authorization": f"Bearer {refresh_token}",
                    "Accept": "application/json"
                }
            )

        logger.info("PNG Refresh Status Code: %s", resp.status_code)
        logger.info("PNG Refresh Response Headers: %s", dict(resp.headers))
        logger.info("PNG Refresh Raw Response: %s", resp.text)

        if resp.status_code != 200:
            raise HTTPException(
                status_code=401,
                detail=f"PNG refresh failed → {resp.text}"
            )

        try:
            json_body = resp.json()
        except Exception as e:
            logger.error("Failed to parse PNG refresh JSON: %s", str(e))
            raise HTTPException(
                status_code=500,
                detail="Invalid JSON from PNG refresh"
            )

        data = json_body.get("data") or {}

        new_access = data.get("token")
        new_refresh = data.get("refresh_token")

        logger.info("New access token present: %s", bool(new_access))
        logger.info("New refresh token present: %s", bool(new_refresh))

        if not new_access:
            raise HTTPException(
                status_code=401,
                # detail=f"Invalid PNG refresh response → {json_body}"
            )

        logger.info(" PNG REFRESH SUCCESS")

        return {
            "access_token": new_access,
            "refresh_token": refresh_token,
            "token_type": "bearer"
        }
    except httpx.RequestError as e:
        logger.error("PNG refresh connection error: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="PNG refresh service unavailable"
        )
async def logout_png_user(token: str) -> dict:
    """Logout from PNG (GET endpoint)."""

    token = token.strip()
    url = f"{settings.PNG_AUTH_BASE_URL}/logout"

    logger.info(" PNG LOGOUT STARTED")
    logger.info("Logout URL: %s", url)
    logger.info("Access token length: %s", len(token))

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json"
                }
            )

        logger.info("PNG Logout Status Code: %s", resp.status_code)
        logger.info("PNG Logout Response: %s", resp.text)

        if resp.status_code != 200:
            raise HTTPException(
                status_code=400,
                detail=f"PNG logout failed → {resp.text}"
            )

        logger.info(" PNG LOGOUT SUCCESS")
        return {"message": "Logged out from PNG"}

    except httpx.RequestError as e:
        logger.error("PNG logout connection error: %s", str(e), exc_info=True)
        raise HTTPException(
            status_code=503,
            detail="PNG logout service unavailable"
        )
async def logout_all_sessions(username: str) -> dict:
    """Terminate all sessions for a user."""
    try:
        logger.info(f"Logout all sessions requested for {username}")
        return {
            "status": "success",
            "message": "Local session terminated. External sessions may still be active."
        }
    except Exception as e:
        logger.error(f"Error during logout for {username}: {str(e)}", exc_info=True)
        raise HTTPException(status_code=500, detail="Logout failed")


async def logout_client(token: str) -> dict:
    """Logout single session by calling external BPCL logout API."""
    async with httpx.AsyncClient() as client:
        try:
            headers = {"Authorization": f"Bearer {token}"}
            response = await client.get(settings.CLIENT_LOGOUT_URL, headers=headers)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as e:
            logger.error(
                f"External logout API error [{e.response.status_code}]: {e.response.text}",
                exc_info=True
            )
            raise HTTPException(status_code=e.response.status_code, detail=f"Logout failed: {e.response.text}")
        except Exception as e:
            logger.error(f"Error calling logout API: {str(e)}", exc_info=True)
            raise HTTPException(status_code=503, detail="Logout service unavailable")


async def blacklist_token(db: AsyncSession, token: str) -> None:
    """Decode token and add JTI to blacklist."""
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        jti = payload.get("jti")
        if jti:
            stmt = select(TokenBlacklist).where(TokenBlacklist.jti == jti)
            if not (await db.scalar(stmt)):
                new_entry = TokenBlacklist(jti=jti)
                db.add(new_entry)
                await db.commit()
                logger.info(f"Token (JTI: {jti}) blacklisted successfully.")
    except JWTError:
        logger.warning("Attempted to blacklist invalid token.")
    except Exception as e:
        logger.error(f"Error blacklisting token: {e}")
        await db.rollback()

async def save_refresh_token(
    db: AsyncSession,
    user_id: int,
    refresh_token: str,
    expires_at
) -> None:
    """Save refresh token to database."""
    try:
        new_token = RefreshToken(
            token=refresh_token,
            user_id=user_id,
            expires_at=expires_at
        )
        db.add(new_token)
        await db.commit()
        logger.info(f"Refresh token saved for user {user_id}")
    except ProgrammingError as e:
        await db.rollback()
        if _is_missing_refresh_tokens_table(e):
            logger.error("Refresh tokens table missing while saving token.")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Refresh tokens table missing. Run alembic upgrade head."
            )
        logger.error(f"Error saving refresh token for user {user_id}: {str(e)}", exc_info=True)
        raise
    except Exception as e:
        logger.error(f"Error saving refresh token for user {user_id}: {str(e)}", exc_info=True)
        await db.rollback()
        raise


async def verify_and_rotate_refresh_token(
    db: AsyncSession,
    refresh_token: str
) -> tuple[str, str, User]:
    """Verify refresh token and issue new access token."""
    try:
        payload = security.verify_refresh_token(refresh_token)
        user_id = int(payload["sub"])

        stmt = select(RefreshToken).where(
            RefreshToken.token == refresh_token,
            RefreshToken.user_id == user_id,
            RefreshToken.revoked == False
        )
        db_token = await db.scalar(stmt)

        if not db_token:
            logger.warning(f"Refresh token not found or already revoked for user {user_id}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or revoked refresh token"
            )

        if db_token.expires_at < datetime.now(timezone.utc):
            logger.warning(f"Expired refresh token used by user {user_id}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Refresh token expired"
            )

        user = await user_service.get(db, pk_id=user_id)
        if not user or not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found or inactive"
            )

        new_access_token = security.create_access_token(subject=user.id)

        logger.info(f"Refresh token verified successfully for user {user_id}")
        return new_access_token, refresh_token, user
    except JWTError as e:
        logger.warning(f"Invalid refresh token: {str(e)}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token"
        )
    except ProgrammingError as e:
        await db.rollback()
        if _is_missing_refresh_tokens_table(e):
            logger.error("Refresh tokens table missing during refresh token rotation.")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Refresh tokens table missing. Run alembic upgrade head."
            )
        raise


async def revoke_all_user_refresh_tokens(db: AsyncSession, user_id: int) -> None:
    """Revoke all refresh tokens for a user (logout from all devices)."""
    try:
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked == False
            )
            .values(revoked=True, revoked_at=datetime.now(timezone.utc))
        )
        await db.execute(stmt)
        await db.commit()
        logger.info(f"All refresh tokens revoked for user {user_id}")
    except ProgrammingError as e:
        await db.rollback()
        if _is_missing_refresh_tokens_table(e):
            logger.error("Refresh tokens table missing while revoking tokens for user %s.", user_id)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Refresh tokens table missing. Run alembic upgrade head."
            )
        logger.error(f"Error revoking all refresh tokens for user {user_id}: {str(e)}", exc_info=True)
        raise
    except Exception as e:
        logger.error(f"Error revoking all refresh tokens for user {user_id}: {str(e)}", exc_info=True)
        await db.rollback()

# """Authentication service for user credential verification and token validation."""
#
# import httpx
# import json
# import logging
# from datetime import datetime, timedelta, timezone, time
# from typing import Tuple, Dict, Any
#
# from fastapi import Depends, HTTPException, status
# from fastapi.security import OAuth2PasswordBearer
# from sqlalchemy.ext.asyncio import AsyncSession
# from sqlalchemy.exc import ProgrammingError
# from sqlalchemy import select, update
# from jose import JWTError, jwt
# from pydantic import ValidationError
#
# from app.core import security
# from app.core.config import settings
# from app.core.database import get_db
# from app.core.permission import ROLE_PERMISSIONS
# from app.modules.users.models import User
# from app.modules.users.service import user_service
# from app.modules.utils.png_client import png_client
# from app.modules.utils.png_encrypt import encrypt_password
# from .schemas import TokenPayload, ClientVerifyOTPRequest, ClientLoginRequest, ClientFullResponse
# from .models import RefreshToken, TokenBlacklist
# from ...core.redis import get_redis
#
# logger = logging.getLogger(__name__)
# oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/auth/token")
#
#
# def _is_missing_refresh_tokens_table(exc: Exception) -> bool:
#     """Check if exception is due to missing refresh_tokens table."""
#     orig = getattr(exc, "orig", None)
#     if getattr(orig, "__class__", None) is not None:
#         if orig.__class__.__name__ == "UndefinedTableError":
#             return True
#     return 'relation "refresh_tokens" does not exist' in str(exc)
#
#
# async def authenticate_user(db: AsyncSession, email: str, password: str) -> User:
#     """Verify user credentials against database."""
#     try:
#         user = await user_service.get_by_email(db=db, email=email)
#
#         if not user or not security.verify_password(password, user.hashed_password) or not user.is_active:
#             logger.warning(f"Failed login attempt for email: {email}")
#             raise HTTPException(
#                 status_code=status.HTTP_401_UNAUTHORIZED,
#                 detail="Incorrect username or password",
#                 headers={"WWW-Authenticate": "Bearer"},
#             )
#         logger.info(f"User authenticated successfully: {email}")
#         return user
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error(f"Error authenticating user {email}: {str(e)}", exc_info=True)
#         raise e
#
#
# async def get_current_user(
#     db: AsyncSession = Depends(get_db), token: str = Depends(oauth2_scheme)
# ) -> User:
#     """Decode JWT and fetch authenticated user from database."""
#     credentials_exception = HTTPException(
#         status_code=status.HTTP_401_UNAUTHORIZED,
#         detail="Could not validate credentials",
#         headers={"WWW-Authenticate": "Bearer"},
#     )
#     try:
#         payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
#         token_data = TokenPayload(**payload)
#     except (JWTError, ValidationError):
#         raise credentials_exception
#
#     user = await user_service.get(db, pk_id=token_data.sub)
#
#     if user is None:
#         raise credentials_exception
#
#     return user
#
#
# async def get_current_active_user(
#     current_user: User = Depends(get_current_user)
# ) -> User:
#     """Ensure user is active."""
#     if not current_user.is_active:
#         raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Inactive user")
#     return current_user
#
#
# def require_permission(permission: str):
#     """Check for specific permission based on user role."""
#     async def permission_checker(
#             current_user: User = Depends(get_current_active_user)
#     ) -> User:
#         user_role = current_user.role.name if current_user.role else None
#         user_permissions = ROLE_PERMISSIONS.get(user_role, set())
#
#         if permission not in user_permissions:
#             raise HTTPException(
#                 status_code=status.HTTP_403_FORBIDDEN,
#                 detail=f"Operation not permitted. Requires permission: '{permission}'",
#             )
#         return current_user
#
#     return permission_checker
#
#
# async def initiate_client_login(encrypted_payload: ClientLoginRequest) -> None:
#     """Proxy encrypted login request to client API to trigger OTP."""
#     async with httpx.AsyncClient() as client:
#         try:
#             response = await client.post(settings.CLIENT_LOGIN_URL, json=encrypted_payload.model_dump())
#             response.raise_for_status()
#             if response.json().get("status") != "success":
#                 raise HTTPException(status_code=401, detail="Invalid credentials via client API.")
#             return response.json()
#         except Exception as e:
#             logger.error(f"Error initiating client login: {str(e)}", exc_info=True)
#             raise HTTPException(status_code=503, detail=f"Client authentication service is unavailable: {str(e)}.")
#
#
# async def verify_client_otp_and_provision_user(
#         db: AsyncSession, otp_request: ClientVerifyOTPRequest
# ) -> tuple[str, User]:
#     """Verify OTP with external client API and provision user in local database."""
#     async with httpx.AsyncClient() as client:
#         try:
#             response = await client.post(
#                 settings.CLIENT_VERIFY_OTP_URL,
#                 json=otp_request.model_dump()
#             )
#
#             if response.status_code != 200:
#                 if response.status_code == 409:
#                     raise HTTPException(
#                         status_code=409,
#                         detail=f"User already logged in: {response.text}"
#                     )
#                 error_body = response.text
#                 logger.error(f"External API Error [{response.status_code}]: {error_body}")
#                 raise HTTPException(
#                     status_code=401,
#                     detail=f"OTP verification failed: {error_body}"
#                 )
#
#             response.raise_for_status()
#             client_response = ClientFullResponse(**response.json())
#
#             png_token = client_response.data.token
#             username = otp_request.username
#
#             logger.info(f"PNG Token received for user: {username}")
#
#             if client_response.status != "success":
#                 raise HTTPException(
#                     status_code=401,
#                     detail="Invalid OTP or username"
#                 )
#
#             external_user_data = client_response.data.user.model_dump()
#             external_user_data["email"] = username
#
#             local_user = await user_service.get_or_create_by_external_data(
#                 db=db,
#                 external_user_data=external_user_data
#             )
#
#             access_token = security.create_access_token(subject=str(local_user.id))
#
#             logger.info(f"User authenticated successfully: {username}")
#
#             return access_token, local_user
#
#         except HTTPException:
#             raise
#         except ValidationError as e:
#             logger.error(
#                 f"Client API response structure mismatch: {e}",
#                 exc_info=True
#             )
#             raise HTTPException(
#                 status_code=502,
#                 detail="Invalid response from authentication provider"
#             )
#         except Exception as e:
#             logger.error(
#                 f"Error verifying client OTP: {str(e)}",
#                 exc_info=True
#             )
#             raise HTTPException(
#                 status_code=503,
#                 detail="Client OTP verification service unavailable"
#             )
# async def logout_client(token: str) -> dict:
#     """Logout single session by calling external BPCL logout API."""
#     async with httpx.AsyncClient() as client:
#         try:
#             headers = {"Authorization": f"Bearer {token}"}
#             response = await client.get(settings.CLIENT_LOGOUT_URL, headers=headers)
#             response.raise_for_status()
#             return response.json()
#         except httpx.HTTPStatusError as e:
#             logger.error(
#                 f"External logout API error [{e.response.status_code}]: {e.response.text}",
#                 exc_info=True
#             )
#             raise HTTPException(
#                 status_code=e.response.status_code,
#                 detail=f"Logout failed: {e.response.text}"
#             )
#         except Exception as e:
#             logger.error(f"Error calling logout API: {str(e)}", exc_info=True)
#             raise HTTPException(
#                 status_code=503,
#                 detail="Logout service unavailable"
#             )
#
#
# async def logout_all_sessions(username: str) -> dict:
#     """Terminate all sessions for a user."""
#     try:
#         logger.warning(
#             f"Logout all sessions requested for {username} - "
#             "External API integration disabled (Redis removed)"
#         )
#
#         return {
#             "status": "success",
#             "message": "Local session terminated. External sessions may still be active."
#         }
#
#     except Exception as e:
#         logger.error(
#             f"Error during logout for {username}: {str(e)}",
#             exc_info=True
#         )
#         raise HTTPException(
#             status_code=500,
#             detail="Logout failed"
#         )
#
#
# async def blacklist_token(db: AsyncSession, token: str) -> None:
#     """Decode token and add JTI to blacklist."""
#     try:
#         payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
#         jti = payload.get("jti")
#         if jti:
#              from sqlalchemy import select
#              stmt = select(TokenBlacklist).where(TokenBlacklist.jti == jti)
#              if not (await db.scalar(stmt)):
#                  new_entry = TokenBlacklist(jti=jti)
#                  db.add(new_entry)
#                  await db.commit()
#                  logger.info(f"Token (JTI: {jti}) blacklisted successfully.")
#     except JWTError:
#         logger.warning("Attempted to blacklist invalid token.")
#         pass
#     except Exception as e:
#          logger.error(f"Error blacklisting token: {e}")
#          await db.rollback()
#
#
# async def save_refresh_token(
#     db: AsyncSession,
#     user_id: int,
#     refresh_token: str,
#     expires_at
# ) -> None:
#     """Save refresh token to database."""
#     try:
#         new_token = RefreshToken(
#             token=refresh_token,
#             user_id=user_id,
#             expires_at=expires_at
#         )
#         db.add(new_token)
#         await db.commit()
#         logger.info(f"Refresh token saved for user {user_id}")
#     except ProgrammingError as e:
#         await db.rollback()
#         if _is_missing_refresh_tokens_table(e):
#             logger.error("Refresh tokens table missing while saving token.")
#             raise HTTPException(
#                 status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
#                 detail="Refresh tokens table missing. Run alembic upgrade head."
#             )
#         logger.error(f"Error saving refresh token for user {user_id}: {str(e)}", exc_info=True)
#         raise
#     except Exception as e:
#         logger.error(f"Error saving refresh token for user {user_id}: {str(e)}", exc_info=True)
#         await db.rollback()
#         raise
#
#
# async def verify_and_rotate_refresh_token(
#     db: AsyncSession,
#     refresh_token: str
# ) -> tuple[str, str, User]:
#     """Verify refresh token and issue new access token."""
#     try:
#         payload = security.verify_refresh_token(refresh_token)
#         user_id = int(payload["sub"])
#
#         stmt = select(RefreshToken).where(
#             RefreshToken.token == refresh_token,
#             RefreshToken.user_id == user_id,
#             RefreshToken.revoked == False
#         )
#         db_token = await db.scalar(stmt)
#
#         if not db_token:
#             logger.warning(f"Refresh token not found or already revoked for user {user_id}")
#             raise HTTPException(
#                 status_code=status.HTTP_401_UNAUTHORIZED,
#                 detail="Invalid or revoked refresh token"
#             )
#
#         if db_token.expires_at < datetime.now(timezone.utc):
#             logger.warning(f"Expired refresh token used by user {user_id}")
#             raise HTTPException(
#                 status_code=status.HTTP_401_UNAUTHORIZED,
#                 detail="Refresh token expired"
#             )
#
#         user = await user_service.get(db, pk_id=user_id)
#         if not user or not user.is_active:
#             raise HTTPException(
#                 status_code=status.HTTP_401_UNAUTHORIZED,
#                 detail="User not found or inactive"
#             )
#
#         new_access_token = security.create_access_token(subject=user.id)
#
#         logger.info(f"Refresh token verified successfully for user {user_id}")
#         return new_access_token, refresh_token, user
#     except JWTError as e:
#         logger.warning(f"Invalid refresh token: {str(e)}")
#         raise HTTPException(
#             status_code=status.HTTP_401_UNAUTHORIZED,
#             detail="Invalid refresh token"
#         )
#     except ProgrammingError as e:
#         await db.rollback()
#         if _is_missing_refresh_tokens_table(e):
#             logger.error("Refresh tokens table missing during refresh token rotation.")
#             raise HTTPException(
#                 status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
#                 detail="Refresh tokens table missing. Run alembic upgrade head."
#             )
#         raise
#
#
# async def revoke_all_user_refresh_tokens(db: AsyncSession, user_id: int) -> None:
#     """Revoke all refresh tokens for a user (logout from all devices)."""
#     try:
#         stmt = (
#             update(RefreshToken)
#             .where(
#                 RefreshToken.user_id == user_id,
#                 RefreshToken.revoked == False
#             )
#             .values(revoked=True, revoked_at=datetime.now(timezone.utc))
#         )
#         await db.execute(stmt)
#         await db.commit()
#         logger.info(f"All refresh tokens revoked for user {user_id}")
#     except ProgrammingError as e:
#         await db.rollback()
#         if _is_missing_refresh_tokens_table(e):
#             logger.error("Refresh tokens table missing while revoking tokens for user %s.", user_id)
#             raise HTTPException(
#                 status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
#                 detail="Refresh tokens table missing. Run alembic upgrade head."
#             )
#         logger.error(f"Error revoking all refresh tokens for user {user_id}: {str(e)}", exc_info=True)
#         raise
#     except Exception as e:
#         logger.error(f"Error revoking all refresh tokens for user {user_id}: {str(e)}", exc_info=True)
#         await db.rollback()
# async def authenticate_with_png(
#     db: AsyncSession,
#     encrypted_data: str,
#     encrypted_aes_key: str,
#     encrypted_iv: str
# ) -> Tuple[str, User]:
#     """
#     Authenticate user via PNG generate-token API.
#     Provisions user locally, stores PNG tokens in Redis,
#     and returns local access JWT.
#     """
#
#     logger.info("PNG authentication started")
#
#     try:
#         # 1. Call PNG generate-token
#         png_response = await png_client.generate_token(
#             encrypted_data=encrypted_data,
#             encrypted_aes_key=encrypted_aes_key,
#             encrypted_iv=encrypted_iv,
#             platform="Asset"
#         )
#
#         data = png_response.get("data") or {}
#
#         png_access_token = data.get("token")
#         png_refresh_token = data.get("refresh_token")
#         png_user = data.get("user")
#
#         if not png_access_token or not png_refresh_token or not png_user:
#             logger.error("PNG response missing required fields")
#             raise HTTPException(
#                 status_code=status.HTTP_401_UNAUTHORIZED,
#                 detail="PNG authentication failed"
#             )
#
#         logger.info(
#             "PNG access token received (masked): %s...%s | length=%s",
#             png_access_token[:100],
#             png_access_token[-100:],
#             len(png_access_token)
#         )
#
#         logger.info(
#             "PNG refresh token received (masked): %s...%s | length=%s",
#             png_refresh_token[:100],
#             png_refresh_token[-100:],
#             len(png_refresh_token)
#         )
#
#         # 2. Provision / Sync Local User
#         external_user_data = {
#             "email": png_user.get("email"),
#             "admin_id": png_user.get("admin_id"),
#             "first_name": png_user.get("first_name"),
#             "last_name": png_user.get("last_name"),
#             "user_role": png_user.get("user_role"),
#             "mobile": png_user.get("mobile", ""),
#             "is_active": png_user.get("is_active", True),
#         }
#
#         local_user = await user_service.get_or_create_by_external_data(
#             db=db,
#             external_user_data=external_user_data
#         )
#
#         logger.info("Local user ready → user_id=%s", local_user.id)
#
#         # 3. Store PNG tokens in Redis
#         redis = await get_redis()
#
#         await redis.setex(
#             f"png_access:{local_user.id}",
#             900,  # 15 minutes (PNG access token expiry)
#             png_access_token
#         )
#
#         await redis.setex(
#             f"png_refresh:{local_user.id}",
#             86400,  # 1 day (adjust if PNG defines TTL)
#             png_refresh_token
#         )
#
#         logger.info(
#             "PNG tokens stored in Redis for user_id=%s",
#             local_user.id
#         )
#
#         # 4. Issue Local JWT
#         local_access_token = security.create_access_token(
#             subject=str(local_user.id)
#         )
#
#         logger.info(
#             "Local JWT issued successfully for user_id=%s",
#             local_user.id
#         )
#
#         return local_access_token, local_user
#
#     except HTTPException:
#         raise
#
#     except Exception:
#         logger.exception("PNG authentication failure")
#         raise HTTPException(
#             status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
#             detail="PNG authentication service unavailable"
#         )
# async def refresh_png_token(user_id: int) -> None:
#     """
#     Refresh PNG access token using stored refresh token.
#     """
#     logger.info("Refreshing PNG token for user_id=%s", user_id)
#
#
#     redis = await get_redis()
#     session_raw = await redis.get(f"png_session:{user_id}")
#
#     if not session_raw:
#         logger.warning("PNG session not found for refresh user_id=%s", user_id)
#         raise HTTPException(status_code=401, detail="PNG session missing")
#
#     session = json.loads(session_raw)
#     refresh_token = session.get("refresh_token")
#
#     if not refresh_token:
#         logger.warning("Refresh token missing for user_id=%s", user_id)
#         raise HTTPException(status_code=401, detail="PNG refresh token missing")
#
#     logger.debug(
#         "Using refresh token (masked): %s...%s",
#         refresh_token[:10],
#         refresh_token[-10:]
#     )
#
#     async with httpx.AsyncClient(timeout=10.0) as client:
#         response = await client.post(
#             f"{settings.PNG_AUTH_BASE_URL}/refresh-token",
#             headers={"Authorization": f"Bearer {refresh_token}"}
#         )
#
#     if response.status_code != 200:
#         logger.error(
#             "PNG refresh failed user_id=%s status=%s body=%s",
#             user_id,
#             response.status_code,
#             response.text
#         )
#         raise HTTPException(status_code=401, detail="PNG refresh failed")
#
#     refreshed_data = response.json().get("data", {})
#
#     new_access_token = refreshed_data.get("token")
#     new_refresh_token = refreshed_data.get("refresh_token")
#
#     logger.info(
#         "PNG refresh successful → new_access_len=%s new_refresh_len=%s",
#         len(new_access_token),
#         len(new_refresh_token)
#     )
#
#     decoded = jwt.decode(
#         new_access_token,
#         options={"verify_signature": False}
#     )
#
#     expires_at = decoded.get("exp")
#
#     await redis.set(
#         f"png_session:{user_id}",
#         json.dumps({
#             "access_token": new_access_token,
#             "refresh_token": new_refresh_token,
#             "expires_at": expires_at
#         })
#     )
#
#     logger.info("PNG session updated after refresh user_id=%s", user_id)
#
# async def verify_png_session(user_id: int) -> None:
#     """
#     Validate PNG session and auto-refresh if expired.
#     """
#     logger.debug("Verifying PNG session user_id=%s", user_id)
#
#     redis = await get_redis()
#     session_raw = await redis.get(f"png_session:{user_id}")
#
#     if not session_raw:
#         logger.warning("PNG session missing user_id=%s", user_id)
#         raise HTTPException(status_code=401, detail="PNG session expired")
#
#     session = json.loads(session_raw)
#
#     access_token = session.get("access_token")
#     expires_at = session.get("expires_at")
#
#     current_time = int(time.time())
#
#     if expires_at and current_time >= expires_at:
#         logger.info("PNG token expired for user_id=%s", user_id)
#         await refresh_png_token(user_id)
#         session_raw = await redis.get(f"png_session:{user_id}")
#         session = json.loads(session_raw)
#         access_token = session.get("access_token")
#
#     async with httpx.AsyncClient(timeout=10.0) as client:
#         response = await client.post(
#             f"{settings.PNG_AUTH_BASE_URL}/asset-om-auth/auth-verify",
#             headers={"Authorization": f"Bearer {access_token}"}
#         )
#
#     if response.status_code != 200:
#         logger.warning(
#             "PNG auth-verify failed user_id=%s status=%s",
#             user_id,
#             response.status_code
#         )
#         raise HTTPException(status_code=401, detail="PNG session invalid")
#
#     logger.debug("PNG session verified user_id=%s", user_id)
# async def refresh_png_session(
#     db: AsyncSession,
#     user_id: int
# ) -> str:
#     """
#     Refresh PNG access token using stored refresh token in Redis.
#     """
#
#     redis = await get_redis()
#
#     refresh_key = f"png_refresh:{user_id}"
#     access_key = f"png_access:{user_id}"
#
#     png_refresh_token = await redis.get(refresh_key)
#
#     if not png_refresh_token:
#         logger.warning("PNG refresh token missing for user_id=%s", user_id)
#         raise HTTPException(
#             status_code=status.HTTP_401_UNAUTHORIZED,
#             detail="PNG session expired"
#         )
#
#     logger.info(
#         "Calling PNG refresh-token API for user_id=%s",
#         user_id
#     )
#
#     try:
#         async with httpx.AsyncClient(timeout=10.0) as client:
#             response = await client.post(
#                 f"{settings.PNG_AUTH_BASE_URL}/refresh-token",
#                 headers={
#                     "Authorization": f"Bearer {png_refresh_token}"
#                 }
#             )
#
#         if response.status_code != 200:
#             logger.warning(
#                 "PNG refresh failed for user_id=%s status=%s",
#                 user_id,
#                 response.status_code
#             )
#             await redis.delete(refresh_key)
#             await redis.delete(access_key)
#
#             raise HTTPException(
#                 status_code=status.HTTP_401_UNAUTHORIZED,
#                 detail="PNG refresh failed"
#             )
#
#         data = response.json().get("data", {})
#
#         new_access = data.get("token")
#         new_refresh = data.get("refresh_token")
#
#         if not new_access or not new_refresh:
#             logger.error("PNG refresh response invalid for user_id=%s", user_id)
#             raise HTTPException(
#                 status_code=status.HTTP_401_UNAUTHORIZED,
#                 detail="Invalid PNG refresh response"
#             )
#
#         # Update Redis
#         await redis.setex(access_key, 900, new_access)
#         await redis.setex(refresh_key, 86400, new_refresh)
#
#         logger.info(
#             "PNG tokens updated in Redis for user_id=%s",
#             user_id
#         )
#
#         # Issue new local JWT
#         new_local_token = security.create_access_token(
#             subject=str(user_id)
#         )
#
#         return new_local_token
#
#     except HTTPException:
#         raise
#
#     except Exception:
#         logger.exception("PNG refresh process failed")
#         raise HTTPException(
#             status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
#             detail="PNG refresh service unavailable"
#         )
# async def logout_png_user(
#     db: AsyncSession,
#     local_jwt: str
# ) -> dict:
#     """
#     Logout user from PNG and clear Redis session.
#     No DB blacklist used.
#     """
#     logger.info("Logout process started")
#
#     try:
#         payload = jwt.decode(
#             local_jwt,
#             settings.SECRET_KEY,
#             algorithms=[settings.JWT_ALGORITHM]
#         )
#
#         user_id = payload.get("sub")
#
#         if not user_id:
#             raise HTTPException(status_code=401, detail="Invalid token")
#
#         redis = await get_redis()
#
#         session_raw = await redis.get(f"png_session:{user_id}")
#
#         if session_raw:
#             session = json.loads(session_raw)
#             access_token = session.get("access_token")
#
#             async with httpx.AsyncClient(timeout=10.0) as client:
#                 response = await client.post(
#                     f"{settings.PNG_AUTH_BASE_URL}/asset-om-auth/logout",
#                     headers={"Authorization": f"Bearer {access_token}"}
#                 )
#
#             logger.info(
#                 "PNG logout response user_id=%s status=%s",
#                 user_id,
#                 response.status_code
#             )
#
#         await redis.delete(f"png_session:{user_id}")
#
#         logger.info("Redis session cleared user_id=%s", user_id)
#
#         return {"message": "Logout successful"}
#
#     except JWTError:
#         raise HTTPException(status_code=401, detail="Invalid token")
#
#     except Exception:
#         logger.exception("Logout failure")
#         raise HTTPException(
#             status_code=503,
#             detail="Logout failed"
#         )