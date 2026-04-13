"""
Celery Configuration for Asset Management System
Production setup with daily schedule at 2:00 AM
"""
from celery import Celery
from celery.schedules import crontab
from app.core.config import settings

# Initialize Celery app
celery_app = Celery(
    'asset_management',
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=['app.tasks.exports', 'app.tasks.webhooks']  # Explicitly include tasks
)

# Apply configuration
celery_app.conf.update(
    task_serializer='json',
    accept_content=['json'],
    result_serializer='json',
    timezone='UTC',
    enable_utc=True,
)

# Celery Beat Schedule - Production Configuration (Daily at 2:00 AM UTC)
celery_app.conf.beat_schedule = {
    'export-daily-equipment-task': {
        'task': 'export_daily_equipment_data',
        # Runs daily at 2:00 AM UTC
        'schedule': crontab(hour=2, minute=0),
    },
    'process-onm-webhook-retries-task': {
        'task': 'process_onm_webhook_retries',
        'schedule': crontab(minute=f"*/{settings.ONM_WEBHOOK_RETRY_INTERVAL_MINUTES}"),
    },
}
