import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.modules.webhooks.models import WebhookEvent
from app.celery import celery_app

logger = logging.getLogger(__name__)

sync_engine = create_engine(
    settings.database_url.replace("+asyncpg", ""),
    echo=False,
    pool_pre_ping=True,
)
SyncSessionLocal = sessionmaker(bind=sync_engine, expire_on_commit=False)


def _build_webhook_url() -> str | None:
    webhook_url = settings.ONM_WEBHOOK_URL
    if not webhook_url:
        return None

    if not webhook_url.endswith("/api/v1/webhook/"):
        if webhook_url.endswith("/"):
            webhook_url = f"{webhook_url}api/v1/webhook/"
        else:
            webhook_url = f"{webhook_url}/api/v1/webhook/"

    return webhook_url


def _deliver_webhook(modulename: str, action: str, data: dict) -> tuple[bool, int | None, str | None]:
    webhook_url = _build_webhook_url()
    webhook_secret = settings.ONM_WEBHOOK_SECRET

    if not webhook_url or not webhook_secret:
        return False, None, "ONM webhook URL/secret is not configured"

    payload = {
        "modulename": modulename,
        "action": action,
        "data": data,
    }
    headers = {
        "X-Webhook-Secret": webhook_secret,
        "Content-Type": "application/json",
    }

    try:
        with httpx.Client(timeout=settings.ONM_WEBHOOK_TIMEOUT_SECONDS) as client:
            response = client.post(webhook_url, json=payload, headers=headers)
            response.raise_for_status()
            return True, response.status_code, None
    except httpx.HTTPStatusError as exc:
        return False, exc.response.status_code, exc.response.text
    except Exception as exc:
        return False, None, str(exc)


def _trim_error(error: str | None) -> str | None:
    if error is None:
        return None
    return error[:2000]


@celery_app.task(name="send_onm_webhook")
def send_onm_webhook_task(modulename: str, action: str, data: dict):
    if not settings.ONM_WEBHOOK_URL or not settings.ONM_WEBHOOK_SECRET:
        logger.warning("ONM webhook config missing. Skipping enqueue.")
        return False

    with SyncSessionLocal() as db:
        event = WebhookEvent(
            modulename=modulename,
            action=action,
            payload=data,
            status="pending",
            max_attempts=settings.ONM_WEBHOOK_MAX_ATTEMPTS,
        )
        db.add(event)
        db.commit()

    process_onm_webhook_retries_task.delay()
    return True


@celery_app.task(name="process_onm_webhook_retries")
def process_onm_webhook_retries_task():
    if not settings.ONM_WEBHOOK_URL or not settings.ONM_WEBHOOK_SECRET:
        logger.warning("ONM webhook config missing. Retry processor skipped.")
        return {"processed": 0, "delivered": 0, "failed": 0}

    now = datetime.now(timezone.utc)
    processed = 0
    delivered = 0
    failed = 0

    with SyncSessionLocal() as db:
        events = (
            db.execute(
                select(WebhookEvent)
                .where(
                    WebhookEvent.status.in_(["pending", "retry"]),
                    WebhookEvent.next_retry_at <= now,
                    WebhookEvent.attempt_count < WebhookEvent.max_attempts,
                )
                .order_by(WebhookEvent.next_retry_at.asc())
                .limit(settings.ONM_WEBHOOK_RETRY_BATCH_SIZE)
            )
            .scalars()
            .all()
        )

        for event in events:
            processed += 1
            success, status_code, error = _deliver_webhook(
                modulename=event.modulename,
                action=event.action,
                data=event.payload,
            )

            event.attempt_count = (event.attempt_count or 0) + 1
            event.last_attempt_at = now
            event.response_status_code = status_code
            event.last_error = _trim_error(error)

            if success:
                delivered += 1
                event.status = "success"
                event.delivered_at = now
                continue

            should_stop_retry = event.attempt_count >= event.max_attempts
            if should_stop_retry:
                failed += 1
                event.status = "failed"
                continue

            event.status = "retry"
            delay_minutes = settings.ONM_WEBHOOK_RETRY_INTERVAL_MINUTES * (2 ** (event.attempt_count - 1))
            event.next_retry_at = now + timedelta(minutes=delay_minutes)

        db.commit()

    return {"processed": processed, "delivered": delivered, "failed": failed}
