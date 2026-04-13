"""
Unit tests for Health Check endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestHealthCheck:
    """Test cases for health check endpoints."""

    @pytest.mark.asyncio
    async def test_root_health_check(self, client):
        """Test root health check endpoint."""
        response = await client.get("/")
        
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert "message" in data

    @pytest.mark.asyncio
    async def test_health_endpoint(self, client):
        """Test /health endpoint."""
        response = await client.get("/health")
        
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
