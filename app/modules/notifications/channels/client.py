"""Shared HTTP client singleton for notification channels."""

import httpx
from contextlib import asynccontextmanager
from typing import Optional

from app.core.config import settings


class HTTPClientManager:
    """Singleton HTTP client manager for notification channels."""

    _client: Optional[httpx.AsyncClient] = None

    @classmethod
    def get_client(cls) -> httpx.AsyncClient:
        """Get or create the shared HTTP client."""
        if cls._client is None or cls._client.is_closed:
            cls._client = httpx.AsyncClient(
                timeout=httpx.Timeout(
                    connect=5.0,
                    read=10.0,
                    write=10.0,
                    pool=5.0
                ),
                limits=httpx.Limits(
                    max_connections=100,
                    max_keepalive_connections=20
                ),
                http2=True,  # Enable HTTP/2 for better performance
                follow_redirects=False
            )
        return cls._client

    @classmethod
    async def close(cls):
        """Close the shared HTTP client."""
        if cls._client and not cls._client.is_closed:
            await cls._client.aclose()
            cls._client = None


# Convenience function for getting client
def get_http_client() -> httpx.AsyncClient:
    """Get the shared HTTP client instance."""
    return HTTPClientManager.get_client()
