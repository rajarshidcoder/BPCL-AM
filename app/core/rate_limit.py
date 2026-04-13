from slowapi import Limiter
from fastapi import Request
from app.core.config import settings

def get_client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"

limiter = Limiter(
    key_func=get_client_ip,
    default_limits=[settings.GLOBAL_RATE_LIMIT] if settings.RATE_LIMIT_ENABLED else [],
    enabled=settings.RATE_LIMIT_ENABLED,
    headers_enabled=True,
)
