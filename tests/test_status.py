"""
Unit tests for Status API endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestStatusList:
    """Test cases for GET /api/status/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_statuses_success(self, client, mock_status_response):
        """Test listing all statuses."""
        with patch('app.modules.status.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_status_response])
            
            response = await client.get("/api/status/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_statuses_empty(self, client):
        """Test listing statuses when none exist."""
        with patch('app.modules.status.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/status/")
            
            assert response.status_code == 200
            assert response.json() == []


class TestStatusCreate:
    """Test cases for POST /api/status/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_status_success(self, client, sample_status_data, mock_status_response):
        """Test successful status creation."""
        with patch('app.modules.status.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_status_response)
            
            response = await client.post("/api/status/", json=sample_status_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["status_name"] == mock_status_response.status_name

    @pytest.mark.asyncio
    async def test_create_status_missing_name(self, client):
        """Test status creation without required status_name."""
        response = await client.post(
            "/api/status/",
            json={
                "status_description": "Test description",
                "created_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_status_missing_created_by(self, client):
        """Test status creation without created_by."""
        response = await client.post(
            "/api/status/",
            json={
                "status_name": "Active",
                "status_description": "Active status"
            }
        )
        
        assert response.status_code == 422


class TestStatusGet:
    """Test cases for GET /api/status/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_status_success(self, client, mock_status_response):
        """Test getting a status by ID."""
        with patch('app.modules.status.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_status_response)
            
            response = await client.get("/api/status/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_status_response.id

    @pytest.mark.asyncio
    async def test_get_status_not_found(self, client):
        """Test getting a non-existent status."""
        with patch('app.modules.status.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=None)
            
            response = await client.get("/api/status/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Status not found"


class TestStatusUpdate:
    """Test cases for PUT /api/status/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_status_success(self, client, mock_status_response):
        """Test successful status update."""
        with patch('app.modules.status.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_status_response)
            
            response = await client.put(
                "/api/status/1",
                json={
                    "status_name": "Updated Status",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_update_status_not_found(self, client):
        """Test updating a non-existent status."""
        with patch('app.modules.status.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=None)
            
            response = await client.put(
                "/api/status/999",
                json={
                    "status_name": "Updated Status",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Status not found"


class TestStatusDelete:
    """Test cases for DELETE /api/status/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_status_success(self, client):
        """Test successful status deletion."""
        with patch('app.modules.status.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/status/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "Status deleted successfully"

    @pytest.mark.asyncio
    async def test_delete_status_not_found(self, client):
        """Test deleting a non-existent status."""
        with patch('app.modules.status.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=False)
            
            response = await client.delete("/api/status/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Status not found"
