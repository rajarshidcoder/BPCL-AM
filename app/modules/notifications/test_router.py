import logging
from typing import Dict, Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, field_validator

from app.modules.notifications.channels.haptik import send_sms, _normalize_mobile
from app.modules.notifications.channels.email import send_email

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/test", tags=["Notification Testing"])


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class SMSTestRequest(BaseModel):
    """
    mobile_number : raw 10-digit Indian number — app will normalize to 91XXXXXXXXXX internally
    dlt_id        : exact DLT template ID registered on Haptik (e.g. 1107900001234900002)
    variables     : numbered dict matching your DLT template placeholders
                    e.g. {"1": "DRS", "2": "GAS-0001-DRS-001", "3": "GAS-0001-DRS-001-124"}
    """
    mobile_number: str
    dlt_id: str
    variables: Dict[str, Any] = {}

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "mobile_number": "9876543210",
                "dlt_id": "1107900001234900002",
                "variables": {
                    "1": "DRS",
                    "2": "GAS-0001-DRS-001"
                }
            }
        }
    )

    @field_validator("mobile_number")
    @classmethod
    def validate_mobile(cls, v: str) -> str:
        normalized = _normalize_mobile(v)   # reuse your own _normalize_mobile
        if not normalized:
            raise ValueError(
                "Invalid mobile number. Must be 10-digit Indian number or 91XXXXXXXXXX format."
            )
        return v  # return raw — send_sms will normalize again internally

    @field_validator("dlt_id")
    @classmethod
    def validate_dlt_id(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("dlt_id cannot be empty")
        if not v.isdigit():
            raise ValueError("dlt_id must be numeric (e.g. 1107900001234900002)")
        return v


class EmailTestRequest(BaseModel):
    """
    email   : recipient email address
    subject : email subject line (plain text)
    body    : full HTML body — same format your templates.py produces via _html()
    """
    to_email: str
    subject: str
    body: str

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "to_email": "engineer@bpcl.in",
                "subject": "BPCL | Test Notification",
                "body": "<p>Dear Test User,</p><p>This is a test notification from BPCL.</p>"
            }
        }
    )

    @field_validator("to_email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        v = v.strip()
        if "@" not in v or "." not in v.split("@")[-1]:
            raise ValueError("Invalid email address format")
        return v

    @field_validator("subject", "body")
    @classmethod
    def validate_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Field cannot be empty")
        return v


# ---------------------------------------------------------------------------
# Response Schemas
# ---------------------------------------------------------------------------

class SMSTestResponse(BaseModel):
    success: bool
    message: str
    mobile_number: str
    dlt_id: str
    variables_sent: Dict[str, Any]


class EmailTestResponse(BaseModel):
    success: bool
    message: str
    to_email: str
    subject: str


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@router.post(
    "/test-sms",
    response_model=SMSTestResponse,
    summary="Test SMS via Haptik gateway",
    description=(
        "Fires a real SMS using your app's send_sms() → Haptik Interakt V2 API. "
        "Variables must be numbered keys matching DLT template placeholders: "
        "{'1': 'val1', '2': 'val2'}. "
        "Mobile is auto-normalized to 91XXXXXXXXXX internally. "
        "Check server logs for SMS_SENT_SUCCESS or SMS_GATEWAY_REJECTED."
    )
)
async def test_sms_delivery(request: SMSTestRequest):
    logger.info(
        f"[TEST_SMS] Request received → mobile={request.mobile_number}, "
        f"dlt_id={request.dlt_id}, variables={request.variables}"
    )

    try:
        success = await send_sms(
            mobile=request.mobile_number,
            dlt_id=request.dlt_id,
            variables=request.variables
        )
    except Exception as e:
        logger.exception(
            f"[TEST_SMS] Unhandled exception → mobile={request.mobile_number}, "
            f"dlt_id={request.dlt_id}, error={str(e)}"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"send_sms() raised an exception: {str(e)}. Check server logs."
        )

    if not success:
        logger.warning(
            f"[TEST_SMS] Gateway rejected or returned failure → "
            f"mobile={request.mobile_number}, dlt_id={request.dlt_id}"
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"SMS not delivered for mobile={request.mobile_number}, "
                f"dlt_id={request.dlt_id}. "
                "Check server logs for SMS_GATEWAY_REJECTED or SMS_INVALID_MOBILE."
            )
        )

    logger.info(
        f"[TEST_SMS] Delivered successfully → "
        f"mobile={request.mobile_number}, dlt_id={request.dlt_id}"
    )
    return SMSTestResponse(
        success=True,
        message="SMS delivered successfully via Haptik",
        mobile_number=request.mobile_number,
        dlt_id=request.dlt_id,
        variables_sent=request.variables
    )


@router.post(
    "/test-email",
    response_model=EmailTestResponse,
    summary="Test Email via Haptik/Interakt gateway",
    description=(
        "Fires a real email using your app's send_email() → Haptik Interakt V2 API. "
        "Body accepts full HTML — paste output from your templates.py _html() function to verify rendering. "
        "Check server logs for EMAIL_SENT_SUCCESS or EMAIL_GATEWAY_REJECTED."
    )
)
async def test_email_delivery(request: EmailTestRequest):
    logger.info(
        f"[TEST_EMAIL] Request received → to={request.to_email}, "
        f"subject='{request.subject}'"
    )

    try:
        success = await send_email(
            to_email=request.to_email,
            subject=request.subject,
            body=request.body
        )
    except Exception as e:
        logger.exception(
            f"[TEST_EMAIL] Unhandled exception → to={request.to_email}, "
            f"subject='{request.subject}', error={str(e)}"
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"send_email() raised an exception: {str(e)}. Check server logs."
        )

    if not success:
        logger.warning(
            f"[TEST_EMAIL] Gateway rejected or returned failure → "
            f"to={request.to_email}, subject='{request.subject}'"
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"Email not delivered to {request.to_email}. "
                "Check server logs for EMAIL_GATEWAY_REJECTED or missing HAPTIK_API_KEY/SENDER_EMAIL config."
            )
        )

    logger.info(
        f"[TEST_EMAIL] Delivered successfully → "
        f"to={request.to_email}, subject='{request.subject}'"
    )
    return EmailTestResponse(
        success=True,
        message="Email delivered successfully via Haptik/Interakt",
        to_email=request.to_email,
        subject=request.subject
    )
