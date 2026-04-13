"""
Unit tests for TPI Engineers API endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestTpiEngineerList:
    """Test cases for GET /api/tpi-engineers/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_tpi_engineers_success(self, client, mock_tpi_engineer_response):
        """Test listing all TPI engineers."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_tpi_engineer_response])
            
            response = await client.get("/api/tpi-engineers/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_tpi_engineers_empty(self, client):
        """Test listing TPI engineers when none exist."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/tpi-engineers/")
            
            assert response.status_code == 200
            assert response.json() == []

    @pytest.mark.asyncio
    async def test_list_tpi_engineers_with_projects(self, client, mock_tpi_engineer_response):
        """Test listing TPI engineers with their projects."""
        mock_tpi_engineer_response.projects = []
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.list_with_projects = AsyncMock(return_value=[mock_tpi_engineer_response])
            
            response = await client.get("/api/tpi-engineers/with-projects")
            
            assert response.status_code == 200


class TestTpiEngineerCreate:
    """Test cases for POST /api/tpi-engineers/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_tpi_engineer_success(self, client, sample_tpi_engineer_data, mock_tpi_engineer_response):
        """Test successful TPI engineer creation."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_tpi_engineer_response)
            
            response = await client.post("/api/tpi-engineers/", json=sample_tpi_engineer_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["engineer_name"] == mock_tpi_engineer_response.engineer_name

    @pytest.mark.asyncio
    async def test_create_tpi_engineer_missing_name(self, client):
        """Test TPI engineer creation without required engineer_name."""
        response = await client.post(
            "/api/tpi-engineers/",
            json={
                "company_name": "Test Company",
                "created_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_tpi_engineer_missing_created_by(self, client):
        """Test TPI engineer creation without created_by."""
        response = await client.post(
            "/api/tpi-engineers/",
            json={
                "engineer_name": "Test Engineer",
                "company_name": "Test Company"
            }
        )
        
        assert response.status_code == 422


class TestTpiEngineerGet:
    """Test cases for GET /api/tpi-engineers/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_tpi_engineer_success(self, client, mock_tpi_engineer_response):
        """Test getting a TPI engineer by ID."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_tpi_engineer_response)
            
            response = await client.get("/api/tpi-engineers/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_tpi_engineer_response.id

    @pytest.mark.asyncio
    async def test_get_tpi_engineer_not_found(self, client):
        """Test getting a non-existent TPI engineer."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=None)
            
            response = await client.get("/api/tpi-engineers/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "TPI Engineer not found"

    @pytest.mark.asyncio
    async def test_get_tpi_engineer_with_projects(self, client, mock_tpi_engineer_response):
        """Test getting a TPI engineer with projects."""
        mock_tpi_engineer_response.projects = []
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.get_with_projects = AsyncMock(return_value=mock_tpi_engineer_response)
            
            response = await client.get("/api/tpi-engineers/1/with-projects")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_tpi_engineer_with_projects_not_found(self, client):
        """Test getting a non-existent TPI engineer with projects."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.get_with_projects = AsyncMock(return_value=None)
            
            response = await client.get("/api/tpi-engineers/999/with-projects")
            
            assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_get_tpi_engineer_with_asset_types(self, client, mock_tpi_engineer_response):
        """Test getting a TPI engineer with resolved asset types."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.get_with_asset_types = AsyncMock(return_value=mock_tpi_engineer_response)
            
            response = await client.get("/api/tpi-engineers/1/with-asset-types")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_tpi_engineer_with_asset_types_not_found(self, client):
        """Test getting a non-existent TPI engineer with asset types."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.get_with_asset_types = AsyncMock(return_value=None)
            
            response = await client.get("/api/tpi-engineers/999/with-asset-types")
            
            assert response.status_code == 404


class TestTpiEngineerUpdate:
    """Test cases for PUT /api/tpi-engineers/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_tpi_engineer_success(self, client, mock_tpi_engineer_response):
        """Test successful TPI engineer update."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_tpi_engineer_response)
            
            response = await client.put(
                "/api/tpi-engineers/1",
                json={
                    "engineer_name": "Updated Engineer",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_update_tpi_engineer_not_found(self, client):
        """Test updating a non-existent TPI engineer."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=None)
            
            response = await client.put(
                "/api/tpi-engineers/999",
                json={
                    "engineer_name": "Updated Engineer",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "TPI Engineer not found"


class TestTpiEngineerDelete:
    """Test cases for DELETE /api/tpi-engineers/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_tpi_engineer_success(self, client):
        """Test successful TPI engineer deletion."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/tpi-engineers/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "TPI Engineer deleted successfully"

    @pytest.mark.asyncio
    async def test_delete_tpi_engineer_not_found(self, client):
        """Test deleting a non-existent TPI engineer."""
        with patch('app.modules.tpi_engineers.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=False)
            
            response = await client.delete("/api/tpi-engineers/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "TPI Engineer not found"
