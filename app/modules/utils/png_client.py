import httpx
import logging
from typing import Dict, Any

from fastapi import HTTPException
from app.core.config import settings
from app.modules.utils.png_encrypt import encrypt_password

logger = logging.getLogger(__name__)


class PNGClient:

    def __init__(self):
        self.base_url = settings.PNG_AUTH_BASE_URL.rstrip("/")

    def _mask(self, value: str) -> str:
        """Mask sensitive values for logging"""
        if not value or len(value) < 10:
            return "***"
        return f"{value[:6]}...{value[-6:]}"

    def _headers(self, token: str | None = None) -> Dict[str, str]:
        """
        Generate dynamically encrypted headers.
        Includes detailed safe logging.
        """

        logger.info("Generating encrypted PNG headers")

        encrypted_client_id = encrypt_password(
            settings.PNG_CLIENT_ID_PLAIN,
            settings.PNG_ENCRYPTION_KEY
        )

        encrypted_client_secret = encrypt_password(
            settings.PNG_CLIENT_SECRET_PLAIN,
            settings.PNG_ENCRYPTION_KEY
        )

        logger.info(
            f"Encrypted client-id generated: {self._mask(encrypted_client_id)}"
        )
        logger.info(
            f"Encrypted client-secret generated: {self._mask(encrypted_client_secret)}"
        )
        logger.warning(f"[DEBUG] FULL Encrypted Client ID: {encrypted_client_id}")
        logger.warning(f"[DEBUG] FULL Encrypted Client Secret: {encrypted_client_secret}")

        headers = {
            "client_id": encrypted_client_id,
            "client_secret": encrypted_client_secret,
            "Content-Type": "application/json"
        }

        if token:
            headers["Authorization"] = f"Bearer {token}"
            logger.info("Authorization header attached")

        return headers

    async def generate_token(
        self,
        encrypted_data: str,
        encrypted_aes_key: str,
        encrypted_iv: str,
        platform: str = "Asset"
    ) -> Dict[str, Any]:

        url = f"{self.base_url}/generate-token"

        logger.info(f"Calling PNG generate-token → {url}")
        logger.info(f"Platform set to: {platform}")
        logger.info(f"Payload sizes → "
                    f"Data: {len(encrypted_data)}, "
                    f"AESKey: {len(encrypted_aes_key)}, "
                    f"IV: {len(encrypted_iv)}")

        payload = {
            "platform": platform,
            "encryptedData": encrypted_data,
            "encryptedAESKey": encrypted_aes_key,
            "encryptedIV": encrypted_iv
        }

        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.post(
                    url,
                    headers=self._headers(),
                    json=payload
                )

            logger.info(f"PNG response status: {response.status_code}")

            if response.status_code != 200:
                try:
                    error_json = response.json()
                    message = error_json.get("message", "PNG authentication failed")
                    code = error_json.get("data", {}).get("code")
                except Exception:
                    message = response.text
                    code = None

                logger.error(
                    f"PNG API failed [{response.status_code}]: {response.text}"
                )

                raise HTTPException(
                    status_code=response.status_code,
                    detail={
                        "message": message,
                        "png_code": code
                    }
                )

            #  IMPORTANT: return on success
            logger.info("PNG token generation successful")
            return response.json()

        except httpx.TimeoutException:
            logger.error("PNG API timeout")
            raise HTTPException(status_code=504, detail="PNG API timeout")

        except HTTPException:
            #  DO NOT swallow your own HTTPExceptions
            raise

        except Exception as e:
            logger.error(f"Unexpected PNG API error: {str(e)}", exc_info=True)
            raise HTTPException(status_code=500, detail="PNG integration error")

png_client = PNGClient()
