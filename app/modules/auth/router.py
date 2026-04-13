"""
API router for handling the OAuth2-compliant token generation endpoint.
"""
from fastapi import APIRouter, Depends
from fastapi.security import OAuth2PasswordRequestForm
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession
from starlette import status

from app.core import security
from app.core.database import get_db
from .schemas import ClientVerifyOTPRequest, ClientLoginSuccessResponse, ClientLoginRequest, LogoutEmailRequest, \
    RefreshTokenRequest, RefreshTokenResponse, UserAuthOut, PNGLoginRequest
from .service import authenticate_user, verify_client_otp_and_provision_user, initiate_client_login, logout_client, \
    get_current_active_user, logout_all_sessions, verify_and_rotate_refresh_token, save_refresh_token, \
    revoke_all_user_refresh_tokens, authenticate_with_png, oauth2_scheme, logout_png_user, refresh_png_token
from ..users.service import user_service
from ...core.config import settings
from ...core.security import create_access_token
from fastapi import HTTPException #, Header
import logging

logger = logging.getLogger(__name__)

router = APIRouter()
@router.post("/png/login", summary="PNG Login")
async def png_login(
    request: PNGLoginRequest,
    db: AsyncSession = Depends(get_db)
):
    """
    Authenticate via PNG encrypted payload.
    Returns PNG access + refresh tokens.
    """

    try:
        logger.info(
            "PNG login request received → data_len=%s aes_len=%s iv_len=%s",
            len(request.encryptedData),
            len(request.encryptedAESKey),
            len(request.encryptedIV)
        )

        result = await authenticate_with_png(
            db=db,
            encrypted_data=request.encryptedData,
            encrypted_aes_key=request.encryptedAESKey,
            encrypted_iv=request.encryptedIV
        )

        logger.info(
            "PNG login successful → user_id=%s",
            result["user"].id
        )

        return {
            "access_token": result["access_token"],
            "refresh_token": result["refresh_token"],
            "token_type": "bearer",
            "user": UserAuthOut.model_validate(result["user"]),

        }

    except HTTPException:
        raise

    except Exception:
        logger.exception("Unexpected error during PNG login")
        raise HTTPException(
            status_code=500,
            detail="PNG login failed"
        )
@router.post("/png/refresh", response_model=RefreshTokenResponse)
async def refresh_access_token(
    request: RefreshTokenRequest
):
    """
    Refresh PNG access token using PNG refresh token.
    Frontend sends refresh token in body.
    """

    try:
        logger.info("PNG refresh request received")

        tokens = await refresh_png_token(request.refresh_token)

        logger.info("PNG tokens refreshed successfully")

        return tokens

    except HTTPException:
        raise
    except Exception:
        logger.exception("Unexpected error during PNG refresh")
        raise HTTPException(
            status_code=500,
            detail="PNG token refresh failed"
        )


@router.post("/png/log-out", summary="Logout All Sessions")
async def logout(
    token: str = Depends(oauth2_scheme)
):
    """
    Logout current authenticated user from PNG.
    """

    logger.info("Logout request received")

    try:
        result = await logout_png_user(token)

        logger.info("Logout completed successfully")

        return result

    except HTTPException:
        raise
    except Exception:
        logger.exception("Unexpected error during logout")
        raise HTTPException(
            status_code=500,
            detail="Logout failed"
        )
@router.post("/token")
async def login(
    db: AsyncSession = Depends(get_db),
    form_data: OAuth2PasswordRequestForm = Depends()
):
    try:
        logger.info(f"Login request received for user: {form_data.username}")
        user = await authenticate_user(
            db, form_data.username, form_data.password
        )

        # Enforce single active session by revoking existing refresh tokens
        await revoke_all_user_refresh_tokens(db, user.id)

        # Generate access and refresh tokens
        access_token = create_access_token(subject=user.id)
        refresh_token = security.create_refresh_token(subject=user.id)

        # Save refresh token to database
        from datetime import datetime, timedelta, timezone
        from app.core.config import settings
        expires_at = datetime.now(timezone.utc) + timedelta(
            days=settings.REFRESH_TOKEN_EXPIRE_DAYS
        )
        await save_refresh_token(db, user.id, refresh_token, expires_at)
        
        logger.info(f"Tokens generated successfully for user: {user.id}")
        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "user": UserAuthOut.model_validate(user)
        }
    except HTTPException as e:
        logger.warning(f"HTTP error during login for user {form_data.username}: {e.detail}")
        raise e
    except Exception as e:
        logger.error(f"Unexpected error during login for user {form_data.username}: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500, 
            detail=f"An unexpected error occurred: {str(e)}"
        )
@router.post("/client/login", status_code=202, summary="Step 1: Initiate Client Login")
async def client_login_initiate(encrypted_payload: ClientLoginRequest):
    """
    Receives the pre-encrypted payload from our frontend and proxies it to the
    client's login API to trigger the OTP.
    """
    return await initiate_client_login(encrypted_payload)
    # return {"message": "OTP sent successfully"}

# @router.post("/client/verify-otp", response_model=ClientLoginSuccessResponse)
# async def client_login_verify(
#         otp_request: ClientVerifyOTPRequest,
#         db: AsyncSession = Depends(get_db)
# ):
#     try:
#         access_token, user = await verify_client_otp_and_provision_user(
#             db=db, otp_request=otp_request
#         )
#
#         # 🔹 Generate refresh token
#         refresh_token = security.create_refresh_token(subject=user.id)
#
#         # 🔹 Calculate expiry
#         from datetime import datetime, timedelta, timezone
#         expires_at = datetime.now(timezone.utc) + timedelta(
#             days=settings.REFRESH_TOKEN_EXPIRE_DAYS
#         )
#
#         # 🔹 Save refresh token in DB (THIS WAS MISSING)
#         await save_refresh_token(db, user.id, refresh_token, expires_at)
#
#         await db.commit()
#
#         return {
#             "token": {
#                 "access_token": access_token,
#                 "refresh_token": refresh_token,
#                 "token_type": "bearer"
#             },
#             "user": UserAuthOut.model_validate(user)
#         }
#
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error("Client OTP verification failed", exc_info=True)
#         raise HTTPException(
#             status_code=500,
#             detail="OTP verification failed"
#         )

@router.post("/client/verify-otp", response_model=ClientLoginSuccessResponse)
async def client_login_verify(
        otp_request: ClientVerifyOTPRequest,
        db: AsyncSession = Depends(get_db)
):
    external_access_token, external_refresh_token, user = \
        await verify_client_otp_and_provision_user(
            db=db,
            otp_request=otp_request
        )

    return {
        "token": {
            "access_token": external_access_token,
            "refresh_token": external_refresh_token,
            "token_type": "bearer"
        },
        "user": UserAuthOut.model_validate(user)
    }
@router.post("/log-out", summary="Logout by username")
async def logout_by_username(request: LogoutEmailRequest):
    """
    Terminates all sessions for a user identified by email address.

    Args:
        request: Request body containing user email

    Returns:
        Response from external logout API

    Raises:
        HTTPException: On logout failure or service unavailability
    """
    try:
        logger.info(f"Logout request initiated for: {request.email}")
        result = await logout_all_sessions(request.email)
        logger.info(f"User {request.email} logged out successfully")
        return result
    except HTTPException as e:
        logger.warning(f"Logout error for {request.email}: {e.detail}")
        raise
    except Exception as e:
        logger.error(
            f"Unexpected error during logout for {request.email}: {str(e)}",
            exc_info=True
        )
        raise HTTPException(
            status_code=500,
            detail=f"Logout failed: {str(e)}"
        )


@router.post("/client/log-out-pseudo", summary="Logout All Sessions")
async def client_logout_all(current_user=Depends(get_current_active_user)):
    """
    Terminates all sessions for the authenticated user.

    Args:
        current_user: Authenticated user from JWT token

    Returns:
        Response from external logout API

    Raises:
        HTTPException: On logout failure or service unavailability
    """
    try:
        logger.info(f"Logout-all request for user: {current_user.email}")
        result = await logout_all_sessions(current_user.email)
        logger.info(f"User {current_user.email} logged out from all sessions")
        return result
    except HTTPException as e:
        logger.warning(f"Logout-all error for {current_user.email}: {e.detail}")
        raise
    except Exception as e:
        logger.error(
            f"Unexpected error during logout-all for {current_user.email}: {str(e)}",
            exc_info=True
        )
        raise HTTPException(
            status_code=500,
            detail=f"Logout-all failed: {str(e)}"
        )
@router.post("/refresh", response_model=RefreshTokenResponse)
async def refresh_access_token(
    request: RefreshTokenRequest,
    db: AsyncSession = Depends(get_db)
):
    """
    Exchange a valid refresh token for new access and refresh tokens.
    Implements token rotation for enhanced security.
    """
    try:
        logger.info("Refresh token request received")

        new_access_token, new_refresh_token, user = await verify_and_rotate_refresh_token(
            db, request.refresh_token
        )

        logger.info(f"Tokens refreshed successfully for user: {user.id}")
        return {
            "access_token": new_access_token,
            "refresh_token": new_refresh_token,
            "token_type": "bearer"
        }
    except HTTPException as e:
        logger.warning(f"Refresh token error: {e.detail}")
        raise e
    except Exception as e:
        logger.error(f"Unexpected error during token refresh: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Token refresh failed: {str(e)}"
        )

@router.post("/client/log-out-token", summary="Client Logout")
async def client_logout(
        token: str = "Token",
        db: AsyncSession = Depends(get_db)
):
    """
    Logs out user session by blacklisting access token and calling external logout API.

    Args:
        token: Bearer token to invalidate
        db: Database session

    Returns:
        Response from external logout API

    Raises:
        HTTPException: On logout failure
    """
    try:
        from .service import blacklist_token
        await blacklist_token(db, token)
        result = await logout_client(token)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error during logout: {str(e)}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Logout failed: {str(e)}"
        )

#
#
# @router.post("/client/log-out-token", summary="Client Logout")
# async def client_logout(
#     token: str = "Token",
#     db: AsyncSession = Depends(get_db)
#     # current_user = Depends(get_current_active_user) # Optional, but safer to validate
# ):
#     """
#     Verifies user authentication, blacklists the access token, revokes refresh token,
#     and calls BPCL logout API.
#     Requires valid Bearer token in Authorization header.
#     """
#     try:
#         # 1. Blacklist the access token locally to prevent reuse
#         from .service import blacklist_token
#         await blacklist_token(db, token)
#
#         # 2. Call external BPCL Logout
#         result = await logout_client(token)
#         return result
#     except HTTPException:
#         raise
#     except Exception as e:
#         logger.error(f"Unexpected error during logout: {str(e)}", exc_info=True)
#         # Even if external call fails, we successfully blacklisted the token locally.
#         # But we should probably return 200 or warn.
#         # If blacklist succeeded, the user is effectively logged out from our side.
#         raise HTTPException(status_code=500, detail=f"Logout failed: {str(e)}")
#
#
# @router.post("/client/log-out-pseudo", summary="Logout All Sessions")
# async def client_logout_all(current_user = Depends(get_current_active_user)):
#     """
#     Logs out user from all sessions by calling BPCL logout-all API.
#     Automatically uses the authenticated user's email.
#     """
#     try:
#         logger.info(f"Logout-all request for user: {current_user.email}")
#         result = await logout_all_sessions(current_user.email)
#         logger.info(f"User {current_user.email} logged out from all sessions successfully")
#         return result
#     except HTTPException as e:
#         logger.warning(f"Logout-all error for user {current_user.email}: {e.detail}")
#         raise
#     except Exception as e:
#         logger.error(f"Unexpected error during logout-all for user {current_user.email}: {str(e)}", exc_info=True)
#         raise HTTPException(status_code=500, detail=f"Logout-all failed: {str(e)}")
#
# #
# @router.post("/log-out", summary="Logout by username")
# async def logout_by_username(request: LogoutEmailRequest):
#     """
#     Logs out user from all sessions by calling BPCL logout-all API.
#     Accepts username in request body.
#     """
#     try:
#         logger.info(f"Logout request for: {request.email}")
#         result = await logout_all_sessions(request.email)
#         logger.info(f"User {request.email} logged out from all sessions successfully")
#         return result
#     except HTTPException as e:
#         logger.warning(f"Logout error for {request.email}: {e.detail}")
#         raise
#     except Exception as e:
#         logger.error(f"Unexpected error during logout for {request.email}: {str(e)}", exc_info=True)
#         raise HTTPException(status_code=500, detail=f"Logout failed: {str(e)}")


# @router.get("/token-validate", response_model=ClientLoginSuccessResponse, summary="Validate API Key with HelloBPCL")
# async def validate_api_key(
#     db: AsyncSession = Depends(get_db),
#     authorization: str = Header(None, description="Bearer token")
# ):
#     """
#     Validates an API key by forwarding it to hellobpcl.in endpoint.
#     Returns user details from the external API.

#     Headers:
#         - Authorization: Bearer <token>

#     Returns:
#         - token: Access token and type
#         - user: User information
#     """
#     try:
#         logger.info("API key validation request received")

#         # Check if Authorization header is provided
#         if not authorization:
#             logger.warning("Missing Authorization header")
#             raise HTTPException(
#                 status_code=401,
#                 detail="Authorization header is required"
#             )

#         # Extract Bearer token from Authorization header
#         if not authorization.startswith("Bearer "):
#             logger.warning("Invalid Authorization header format")
#             raise HTTPException(
#                 status_code=401,
#                 detail="Invalid Authorization header format. Expected 'Bearer <token>'"
#             )

#         api_key = authorization.replace("Bearer ", "", 1)

#         access_token, user = await validate_api_key_with_hellobpcl(db, api_key)
#         logger.info("API key validation successful")

#         return {
#             "token": {"access_token": access_token, "token_type": "bearer"},
#             "user": user
#         }
#     except HTTPException as e:
#         logger.warning(f"API key validation failed: {e.detail}")
#         raise
#     except Exception as e:
#         logger.error(f"Unexpected error during API key validation: {str(e)}", exc_info=True)
#         raise HTTPException(
#             status_code=500,
#             detail=f"An unexpected error occurred during validation: {str(e)}"
#         )


