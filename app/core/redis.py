import logging
from typing import Optional

import redis.asyncio as redis
from redis.asyncio import Redis

from app.core.config import settings

logger = logging.getLogger(__name__)

redis_client: Optional[Redis] = None


async def init_redis() -> None:
    global redis_client
    if not settings.REDIS_URL:
        logger.warning("No REDIS_URL configured - Redis disabled")
        return
    try:
        redis_client = redis.from_url(
            settings.REDIS_URL,
            decode_responses=True,       # returns str not bytes
            socket_connect_timeout=5,
            socket_timeout=5,
            retry_on_timeout=True,
            ssl_cert_reqs=None,          # required for Azure Redis self-signed cert
        )
        await redis_client.ping()
        logger.info("Redis connection established")
    except Exception as exc:
        logger.error(f"Redis connection failed (app continues without Redis): {exc}")
        redis_client = None


async def close_redis() -> None:
    global redis_client
    if redis_client:
        await redis_client.aclose()      # use aclose() not close() for async client
        redis_client = None
        logger.info("Redis connection closed")


async def get_redis() -> Optional[Redis]:
    """Returns None if Redis is unavailable — always check in caller."""
    return redis_client