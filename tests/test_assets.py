"""
Unit tests for Assets API endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestAssetList:
    """Test cases for GET /api/assets/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_assets_success(self, client, mock_asset_response):
        """Test listing all assets."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_asset_response])
            
            response = await client.get("/api/assets/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_assets_empty(self, client):
        """Test listing assets when none exist."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/assets/")
            
            assert response.status_code == 200
            assert response.json() == []

    @pytest.mark.asyncio
    async def test_list_assets_with_tasks(self, client, mock_asset_response):
        """Test listing assets with their tasks."""
        mock_asset_response.tasks = []
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.list_with_tasks = AsyncMock(return_value=[mock_asset_response])
            
            response = await client.get("/api/assets/with-tasks")
            
            assert response.status_code == 200


class TestAssetCreate:
    """Test cases for POST /api/assets/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_asset_success(self, client, sample_asset_data, mock_asset_response):
        """Test successful asset creation."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_asset_response)
            
            response = await client.post("/api/assets/", json=sample_asset_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["asset_name"] == mock_asset_response.asset_name

    @pytest.mark.asyncio
    async def test_create_asset_missing_name(self, client):
        """Test asset creation without required asset_name."""
        response = await client.post(
            "/api/assets/",
            json={
                "asset_description": "Test description",
                "created_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_asset_missing_created_by(self, client):
        """Test asset creation without created_by."""
        response = await client.post(
            "/api/assets/",
            json={
                "asset_name": "Test Asset",
                "asset_description": "Test description"
            }
        )
        
        assert response.status_code == 422


class TestAssetGet:
    """Test cases for GET /api/assets/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_asset_success(self, client, mock_asset_response):
        """Test getting an asset by ID."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_asset_response)
            
            response = await client.get("/api/assets/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_asset_response.id

    @pytest.mark.asyncio
    async def test_get_asset_not_found(self, client):
        """Test getting a non-existent asset."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=None)
            
            response = await client.get("/api/assets/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Asset not found"

    @pytest.mark.asyncio
    async def test_get_asset_with_tasks(self, client, mock_asset_response):
        """Test getting an asset with its tasks."""
        mock_asset_response.tasks = []
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.get_with_tasks = AsyncMock(return_value=mock_asset_response)
            
            response = await client.get("/api/assets/1/with-tasks")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_asset_with_tasks_not_found(self, client):
        """Test getting a non-existent asset with tasks."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.get_with_tasks = AsyncMock(return_value=None)
            
            response = await client.get("/api/assets/999/with-tasks")
            
            assert response.status_code == 404


class TestAssetUpdate:
    """Test cases for PUT /api/assets/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_asset_success(self, client, mock_asset_response):
        """Test successful asset update."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_asset_response)
            
            response = await client.put(
                "/api/assets/1",
                json={
                    "asset_name": "Updated Asset",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_update_asset_not_found(self, client):
        """Test updating a non-existent asset."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=None)
            
            response = await client.put(
                "/api/assets/999",
                json={
                    "asset_name": "Updated Asset",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Asset not found"


class TestAssetDelete:
    """Test cases for DELETE /api/assets/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_asset_success(self, client):
        """Test successful asset deletion."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/assets/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "Asset deleted successfully"

    @pytest.mark.asyncio
    async def test_delete_asset_not_found(self, client):
        """Test deleting a non-existent asset."""
        with patch('app.modules.assets.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=False)
            
            response = await client.delete("/api/assets/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Asset not found"
