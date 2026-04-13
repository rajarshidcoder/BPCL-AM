"""Unified notification orchestrator for In-App + SMS + Email delivery."""

import logging
from typing import Optional, List, Dict, Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.modules.notifications.channels.email import send_email
from app.modules.notifications.channels.haptik import send_sms
from app.modules.notifications.service import NotificationService
from app.modules.notifications.schemas import NotificationCreate
from app.modules.notifications.templates import TEMPLATES

logger = logging.getLogger(__name__)


def normalize_mobile_for_sms(raw_mobile: str | None) -> str | None:
    """Standardize mobile to 12-digit 91XXXXXXXXXX format."""
    if not raw_mobile:
        return None
    cleaned = (
        str(raw_mobile).strip()
        .replace(" ", "").replace("-", "")
        .replace("(", "").replace(")", "").replace("+", "")
    )
    if not cleaned.isdigit():
        return None
    if len(cleaned) == 10:
        cleaned = f"91{cleaned}"
    return cleaned if 11 <= len(cleaned) <= 15 else None


class NotificationOrchestrator:
    """
    Master notification dispatcher.
    Handles multi-channel delivery with safe string formatting and role mapping.
    """

    @staticmethod
    async def notify(
            db: AsyncSession,
            template_key: str,
            recipients: List[Dict[str, Any]],
            context: Dict[str, Any],
            project_id: Optional[int] = None,
            site_id: Optional[int] = None
    ) -> List[int]:
        """
        Send notifications to multiple recipients across all channels.

        Args:
            db: Database session
            template_key: Template identifier from templates.py
            recipients: List of recipient dicts with keys:
                - user_id: int (required)
                - role: str or UserRole enum (required)
                - name: str (optional, for personalization)
                - mobile: str (optional, for SMS)
                - email: str (optional, for Email)
            context: Template variables dict (e.g., {"asset": "DRS", "project_id": "GAS-001"})
            project_id: Optional project ID for notification context
            site_id: Optional site ID for notification context

        Returns:
            List of created notification IDs
        """
        template = TEMPLATES.get(template_key)
        if not template:
            logger.error(f"NOTIF_ORCH_FAIL | Template Key NOT FOUND: {template_key}")
            return []

        logger.info(f"NOTIF_ORCH_START | Key: {template_key} | Recipients: {len(recipients)}")
        notification_ids = []

        for recipient in recipients:
            try:
                # 1. Standardize User Data
                user_full_name = recipient.get("name") or "User"

                # 2. Extract and Normalize Role (handles Enums or raw strings)
                role_val = recipient.get("role")
                if hasattr(role_val, "value"):
                    role_val = role_val.value
                elif isinstance(role_val, str) and "." in role_val:
                    role_val = role_val.split(".")[-1]

                # 3. Build SAFE CONTEXT — prevents crashes from missing template variables
                safe_context = {
                    "asset": "N/A",
                    "project_id": "N/A",
                    "site_id": "N/A",
                    "date": "N/A",
                    "recipient_name": user_full_name,
                    "bpcl_tm_name": "User",
                    "bpcl_engg_officer_name": "User",
                    "contractor_name": "User",
                    "tpi_name": "User",
                    "supervisor_name": "User",
                }
                safe_context.update(context)

                # 4. Role-specific name injection
                role_key_map = {
                    "TM": "bpcl_tm_name",
                    "BPCL_ENGINEER": "bpcl_engg_officer_name",
                    "CONTRACTOR": "contractor_name",
                    "TPI_ENGINEER": "tpi_name",
                    "SUPERVISOR": "supervisor_name",
                }
                specific_key = role_key_map.get(role_val)
                if specific_key:
                    safe_context[specific_key] = user_full_name

                # 5. Dispatch individual notification
                notification_id = await NotificationOrchestrator._send_to_recipient(
                    db=db,
                    template=template,
                    recipient=recipient,
                    context=safe_context,
                    project_id=project_id,
                    site_id=site_id,
                    role_str=role_val
                )
                if notification_id:
                    notification_ids.append(notification_id)

            except Exception:
                logger.exception(
                    f"NOTIF_RECIPIENT_CRASH | UserID: {recipient.get('user_id')} | Role: {recipient.get('role')}"
                )

        return notification_ids

    @staticmethod
    async def _send_to_recipient(
            db: AsyncSession,
            template,
            recipient: Dict[str, Any],
            context: Dict[str, Any],
            project_id: Optional[int],
            site_id: Optional[int],
            role_str: str
    ) -> Optional[int]:
        """Handles In-App creation and external delivery attempts."""

        sent_channels = []

        # ── Step 1: In-App Notification (always first — primary audit trail) ──
        in_app_msg = template.format_in_app(context)
        notification = await NotificationService.create_notification(
            db,
            NotificationCreate(
                message=in_app_msg,
                owner_role=role_str,
                owner_id=recipient["user_id"],
                asset_type=context.get("asset"),
                project_id=project_id,
                site_id=site_id,
                meta_data={
                    "template_key": template.key,
                    "sent_channels": [],   #  Always initialized — even if SMS/Email fail
                    **context
                }
            )
        )

        logger.info(
            f"NOTIF_DB_SUCCESS | NotifID: {notification.id} | "
            f"User: {recipient['user_id']} | Role: {role_str}"
        )

        # ── Step 2: SMS Channel (send_sms returns plain bool) ──
        if recipient.get("mobile") and template.dlt_id:
            try:
                sms_success = await send_sms(        # ✅ Fixed: no tuple unpack
                    mobile=recipient["mobile"],
                    dlt_id=template.dlt_id,
                    variables=template.extract_sms_variables(context)
                )
                if sms_success:
                    sent_channels.append("SMS")
                    logger.info(
                        f"NOTIF_SMS_SUCCESS | NotifID: {notification.id} | Mobile: {recipient['mobile']}"
                    )
                else:
                    logger.warning(
                        f"NOTIF_SMS_FAILED | NotifID: {notification.id} | Mobile: {recipient['mobile']}"
                    )
            except Exception as e:
                logger.error(
                    f"NOTIF_SMS_DISPATCH_FAIL | NotifID: {notification.id} | Error: {str(e)}"
                )

        # ── Step 3: Email Channel (send_email returns plain bool) ──
        if recipient.get("email"):
            try:
                subj = template.email_subject.format(**context)
                body = template.format_email(context, role=role_str)
                email_success = await send_email(
                    to_email=recipient["email"],
                    subject=subj,
                    body=body
                )
                if email_success:
                    sent_channels.append("EMAIL")
                    logger.info(
                        f"NOTIF_EMAIL_SUCCESS | NotifID: {notification.id} | Email: {recipient['email']}"
                    )
                else:
                    logger.warning(
                        f"NOTIF_EMAIL_FAILED | NotifID: {notification.id} | Email: {recipient['email']}"
                    )
            except Exception as e:
                logger.error(
                    f"NOTIF_EMAIL_DISPATCH_FAIL | NotifID: {notification.id} | Error: {str(e)}"
                )

        # ── Step 4: Persist sent channels back to meta_data ──
        if sent_channels:
            notification.meta_data["sent_channels"] = sent_channels
            flag_modified(notification, "meta_data")
            await db.commit()

        return notification.id

# """Unified notification orchestrator for In-App + SMS + Email delivery."""
#
# import logging
# from typing import Optional, List, Dict,Any
# from sqlalchemy.ext.asyncio import AsyncSession
# from sqlalchemy.orm.attributes import flag_modified
#
# from app.modules.notifications.channels.email import send_email
# from app.modules.notifications.channels.haptik import send_sms
# from app.modules.notifications.service import NotificationService
# from app.modules.notifications.schemas import NotificationCreate
# from app.modules.notifications.templates import TEMPLATES
#
#
# logger = logging.getLogger(__name__)
#
#
# def normalize_mobile_for_sms(raw_mobile: str | None) -> str | None:
#     """
#     Normalize mobile number to E.164 format for Haptik SMS API.
#
#     Handles Indian 10-digit (9876543210 → 919876543210) and international formats.
#     Returns None for invalid inputs.
#     """
#     if not raw_mobile:
#         return None
#
#     cleaned = (
#         raw_mobile.strip()
#         .replace(" ", "")
#         .replace("-", "")
#         .replace("(", "")
#         .replace(")", "")
#         .replace("+", "")
#     )
#
#     if not cleaned.isdigit():
#         return None
#
#     if len(cleaned) == 10:
#         cleaned = f"91{cleaned}"
#
#     if 11 <= len(cleaned) <= 15:
#         return cleaned
#
#     return None
#
# class NotificationOrchestrator:
#     """
#     Master notification dispatcher.
#
#     Sends notifications across all channels:
#     - In-app notifications (stored in database)
#     - SMS (via Jio Haptik)
#     - Email (via Jio Haptik)
#     """
#
#     @staticmethod
#     async def notify(
#             db: AsyncSession,
#             template_key: str,
#             recipients: List[Dict[str, Any]],
#             context: Dict[str, Any],
#             project_id: Optional[int] = None,
#             site_id: Optional[int] = None
#     ) -> List[int]:
#         """
#         Send notifications to multiple recipients across all channels.
#
#         Args:
#             db: Database session
#             template_key: Template identifier from templates.py
#             recipients: List of recipient dicts with keys:
#                 - user_id: int (required)
#                 - role: str (required)
#                 - mobile: str (optional, for SMS)
#                 - email: str (optional, for Email)
#             context: Template variables dict (e.g., {"asset": "DRS", "project_id": "GAS-001"})
#             project_id: Optional project ID for notification context
#             site_id: Optional site ID for notification context
#
#         Returns:
#             List of created notification IDs
#
#         Example:
#             await NotificationOrchestrator.notify(
#                 db=db,
#                 template_key="PROJECT_CREATED",
#                 recipients=[
#                     {
#                         "user_id": 1,
#                         "role": "CONTRACTOR",
#                         "mobile": "919876543210",
#                         "email": "contractor@company.com"
#                     }
#                 ],
#                 context={
#                     "asset": "DRS",
#                     "project_id": "GAS-DAR-DRS-001",
#                     "date": "07-02-2026"
#                 },
#                 project_id=123
#             )
#         """
#         template = TEMPLATES.get(template_key)
#         if not template:
#             logger.error(
#                 "Notification failed - Template not found",
#                 extra={"template_key": template_key}
#             )
#             return []
#
#         notification_ids = []
#
#         for recipient in recipients:
#             try:
#                 # merge base context with recipient-specific name info
#                 merged_context = dict(context) if context else {}
#                 # generic recipient name key is 'recipient_name'
#                 if recipient.get("name"):
#                     merged_context["recipient_name"] = recipient["name"]
#                 # add a role-specific variable if known; use actual UserRole values
#                 from app.core.enums import UserRole
#
#                 role_key_map = {
#                     UserRole.TM.value: "bpcl_tm_name",
#                     UserRole.BPCL_ENGINEER.value: "bpcl_engg_officer_name",
#                     UserRole.CONTRACTOR.value: "contractor_name",
#                     UserRole.TPI_ENGINEER.value: "tpi_name",
#                     UserRole.SUPERVISOR.value: "supervisor_name",
#                 }
#                 # normalize the incoming role value (same logic as _send_to_recipient)
#                 role_val = recipient.get("role")
#                 if hasattr(role_val, 'value'):
#                     role_val = role_val.value
#                 elif isinstance(role_val, str) and "." in role_val:
#                     role_val = role_val.split(".")[-1]
#
#                 role_val_norm = role_val
#                 if role_val_norm in role_key_map and recipient.get("name"):
#                     merged_context[role_key_map[role_val_norm]] = recipient["name"]
#
#                 notification_id = await NotificationOrchestrator._send_to_recipient(
#                     db=db,
#                     template=template,
#                     recipient=recipient,
#                     context=merged_context,
#                     project_id=project_id,
#                     site_id=site_id
#                 )
#                 if notification_id:
#                     notification_ids.append(notification_id)
#
#             except Exception as exc:
#                 logger.exception(
#                     "Notification failed for recipient",
#                     extra={
#                         "template_key": template_key,
#                         "user_id": recipient.get("user_id"),
#                         "error_type": exc.__class__.__name__
#                     }
#                 )
#
#         return notification_ids
#
#     @staticmethod
#     async def _send_to_recipient(
#             db: AsyncSession,
#             template,
#             recipient: Dict[str, any],
#             context: Dict[str, any],
#             project_id: Optional[int],
#             site_id: Optional[int]
#     ) -> Optional[int]:
#         """Send notification to single recipient across all channels."""
#
#         sent_channels = []
#
#         # --- FIX: Safely handle Enum objects for owner_role ---
#         role_val = recipient["role"]
#         if hasattr(role_val, 'value'):
#             role_val = role_val.value
#         elif isinstance(role_val, str) and "." in role_val:
#             # Handle cases where str(Enum) was passed (e.g., "UserRole.TM")
#             role_val = role_val.split(".")[-1]
#         # -----------------------------------------------------
#
#         # 1. In-App Notification (Database)
#         in_app_msg = template.format_in_app(context)
#         notification = await NotificationService.create_notification(
#             db,
#             NotificationCreate(
#                 message=in_app_msg,
#                 owner_role=role_val,  # Use normalized string value
#                 owner_id=recipient["user_id"],
#                 asset_type=context.get("asset"),
#                 project_id=project_id,
#                 site_id=site_id,
#                 meta_data={
#                     "template_key": template.key,
#                     "sent_channels": [],
#                     **context
#                 }
#             )
#         )
#
#         logger.info(
#             f"NOTIF_DB_CREATED | ID: {notification.id} | User: {recipient['user_id']} | Key: {template.key}"
#         )
#
#         # 2. SMS Channel (Jio Haptik)
#         if recipient.get("mobile") and template.dlt_id:
#             try:
#                 sms_vars = template.extract_sms_variables(context)
#                 # Note: haptik.py now handles internal normalization,
#                 # so passing raw mobile here is fine.
#                 sms_success = await send_sms(
#                     mobile=recipient["mobile"],
#                     dlt_id=template.dlt_id,
#                     variables=sms_vars
#                 )
#                 if sms_success:
#                     sent_channels.append("SMS")
#             except Exception as exc:
#                 logger.error(f"NOTIF_SMS_BATCH_ERR | NotifID: {notification.id} | Error: {str(exc)}")
#
#         # 3. Email Channel (Jio Haptik)
#         if recipient.get("email"):
#             try:
#                 email_body = template.format_email(context)
#                 email_subject = template.email_subject.format(**context)
#                 email_success = await send_email(
#                     to_email=recipient["email"],
#                     subject=email_subject,
#                     body=email_body
#                 )
#                 if email_success:
#                     sent_channels.append("EMAIL")
#             except Exception as exc:
#                 logger.error(f"NOTIF_EMAIL_BATCH_ERR | NotifID: {notification.id} | Error: {str(exc)}")
#
#         # Update meta_data with sent channels
#         if sent_channels:
#             notification.meta_data["sent_channels"] = sent_channels
#             flag_modified(notification, "meta_data")
#             await db.commit()
#
#         return notification.id
#