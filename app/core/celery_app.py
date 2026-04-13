from celery import Celery
from celery.schedules import crontab
from app.core.config import settings

# Initialize Celery
celery_app = Celery("bpcl_worker", broker=settings.CELERY_BROKER_URL)

# Configuration
celery_app.conf.update(
    result_backend=settings.CELERY_RESULT_BACKEND,
    task_serializer='json',
    accept_content=['json'],
    result_serializer='json',
    timezone='Asia/Kolkata', # Set to your local time
    enable_utc=True,
)

# Auto-discover tasks (Point this to your tasks file)
celery_app.autodiscover_tasks(['app.tasks.exports'])

# Define the Schedule (Beat)
celery_app.conf.beat_schedule = {
    'daily-equipment-export': {
        'task': 'export_daily_equipment_data', # Must match the @shared_task name
        'schedule': crontab(hour=1, minute=0), # Runs at 1:00 AM daily
    },
}