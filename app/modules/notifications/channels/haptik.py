import httpx
import logging
import json
from typing import Dict, Any, Optional
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from app.core.config import settings
from app.modules.notifications.channels.client import get_http_client

logger = logging.getLogger(__name__)


class HaptikSMSError(Exception):
    """Exception to trigger retries for 5xx errors."""
    pass


def _normalize_mobile(mobile: str) -> Optional[str]:
    """Ensures mobile is in 91XXXXXXXXXX format."""
    if not mobile: return None
    cleaned = str(mobile).strip().replace("+", "").replace(" ", "").replace("-", "")
    if not cleaned.isdigit(): return None
    if len(cleaned) == 10: return f"91{cleaned}"
    if len(cleaned) == 12 and cleaned.startswith("91"): return cleaned
    return None


@retry(
    stop=stop_after_attempt(2),
    wait=wait_exponential(multiplier=1, min=2, max=4),
    retry=retry_if_exception_type((httpx.TimeoutException, httpx.NetworkError, HaptikSMSError)),
    reraise=False
)
async def send_sms(mobile: str, dlt_id: str, variables: Dict[str, Any]) -> bool:
    """Sends SMS via Interakt V2 Single Push API."""
    if not settings.HAPTIK_API_KEY or settings.HAPTIK_API_KEY == "string":
        return False

    final_mobile = _normalize_mobile(mobile)
    if not final_mobile:
        logger.error(f"SMS_INVALID_MOBILE | Raw: {mobile}")
        return False

    # Matches PDF Page 1: Single Push API Structure
    payload = {
        "userDetails": {"number": final_mobile},
        "notification": {
            "type": "sms",
            "templateId": dlt_id,
            "sender": settings.HAPTIK_SENDER_ID,
            "params": variables  # Must be a Dictionary
        }
    }

    url = f"{settings.HAPTIK_BASE_URL}/api/engagements/notifications/v2/push"
    headers = {"x-api-key": settings.HAPTIK_API_KEY, "Content-Type": "application/json"}

    try:
        client = get_http_client()
        response = await client.post(url, json=payload, headers=headers, params={"bot": settings.HAPTIK_BOT_ID},
                                     timeout=10.0)

        # Safely parse response body
        try:
            resp_json = response.json()
        except:
            resp_json = response.text

        # 200, 201, 202 are all successful 'Acceptance' codes
        if response.status_code in [200, 201, 202]:
            logger.info(
                f"SMS_SENT_SUCCESS | To: {final_mobile} | DLT: {dlt_id} | "
                f"Content: {json.dumps(variables)} | Gateway_Resp: {json.dumps(resp_json)}"
            )
            return True

        # Log failures with full context
        error_msg = f"SMS_GATEWAY_REJECTED | Code: {response.status_code} | To: {final_mobile} | Resp: {json.dumps(resp_json)} | Payload: {json.dumps(variables)}"

        if response.status_code >= 500:
            logger.error(error_msg)
            raise HaptikSMSError()  # Retries

        logger.error(error_msg)
        return False

    except (httpx.TimeoutException, httpx.NetworkError) as e:
        logger.error(f"SMS_CONNECTION_ERROR | To: {final_mobile} | Error: {type(e).__name__}")
        raise  # Retries
    except Exception as e:
        logger.error(f"SMS_INTERNAL_CODE_ERROR | To: {final_mobile} | Error: {str(e)}")
        return False