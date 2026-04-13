import httpx
import logging
import json
from typing import Optional
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from app.core.config import settings
from app.modules.notifications.channels.client import get_http_client

logger = logging.getLogger(__name__)

@retry(
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=1, min=2, max=4),
    retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError)),
    reraise=False
)
async def send_email(to_email: str, subject: str, body: str) -> bool:
    """Sends Email via Interakt V2 API using freeTextContent."""
    if not settings.HAPTIK_API_KEY or not settings.HAPTIK_SENDER_EMAIL:
        return False

    payload = {
        "userDetails": {"email": to_email},
        "notification": {
            "type": "email",
            "sender": settings.HAPTIK_SENDER_EMAIL,
            "subject": subject,
            "freeTextContent": body,  # Content of the email
            "cc": [], "bcc": []
        }
    }

    url = f"{settings.HAPTIK_BASE_URL}/api/engagements/notifications/v2/push"
    headers = {"x-api-key": settings.HAPTIK_API_KEY, "Content-Type": "application/json"}

    try:
        client = get_http_client()
        response = await client.post(url, json=payload, headers=headers, params={"bot": settings.HAPTIK_BOT_ID}, timeout=10.0)

        try: resp_json = response.json()
        except: resp_json = response.text

        if response.status_code in [200, 201, 202]:
            logger.info(
                f"EMAIL_SENT_SUCCESS | To: {to_email} | Subject: {subject} | "
                f"Gateway_Resp: {json.dumps(resp_json)}"
            )
            return True

        logger.error(
            f"EMAIL_GATEWAY_REJECTED | Code: {response.status_code} | "
            f"To: {to_email} | Resp: {json.dumps(resp_json)}"
        )
        return False

    except Exception as e:
        logger.error(f"EMAIL_INTERNAL_CODE_ERROR | To: {to_email} | Error: {str(e)}")
        return False
 
