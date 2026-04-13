"""
Unit tests for Contractors API endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestContractorList:
    """Test cases for GET /api/contractors/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_contractors_success(self, client, mock_contractor_response):
        """Test listing all contractors."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_contractor_response])
            
            response = await client.get("/api/contractors/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_contractors_empty(self, client):
        """Test listing contractors when none exist."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/contractors/")
            
            assert response.status_code == 200
            assert response.json() == []

    @pytest.mark.asyncio
    async def test_list_contractors_with_projects(self, client, mock_contractor_response):
        """Test listing contractors with their projects."""
        mock_contractor_response.projects = []
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.list_with_projects = AsyncMock(return_value=[mock_contractor_response])
            
            response = await client.get("/api/contractors/with-projects")
            
            assert response.status_code == 200


class TestContractorCreate:
    """Test cases for POST /api/contractors/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_contractor_success(self, client, sample_contractor_data, mock_contractor_response):
        """Test successful contractor creation."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_contractor_response)
            
            response = await client.post("/api/contractors/", json=sample_contractor_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["contractor_name"] == mock_contractor_response.contractor_name

    @pytest.mark.asyncio
    async def test_create_contractor_missing_name(self, client):
        """Test contractor creation without required contractor_name."""
        response = await client.post(
            "/api/contractors/",
            json={
                "company_name": "Test Company",
                "created_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_contractor_missing_created_by(self, client):
        """Test contractor creation without created_by."""
        response = await client.post(
            "/api/contractors/",
            json={
                "contractor_name": "Test Contractor",
                "company_name": "Test Company"
            }
        )
        
        assert response.status_code == 422


class TestContractorGet:
    """Test cases for GET /api/contractors/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_contractor_success(self, client, mock_contractor_response):
        """Test getting a contractor by ID."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_contractor_response)
            
            response = await client.get("/api/contractors/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_contractor_response.id

    @pytest.mark.asyncio
    async def test_get_contractor_not_found(self, client):
        """Test getting a non-existent contractor."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=None)
            
            response = await client.get("/api/contractors/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Contractor not found"

    @pytest.mark.asyncio
    async def test_get_contractor_with_projects(self, client, mock_contractor_response):
        """Test getting a contractor with its projects."""
        mock_contractor_response.projects = []
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.get_with_projects = AsyncMock(return_value=mock_contractor_response)
            
            response = await client.get("/api/contractors/1/with-projects")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_contractor_with_projects_not_found(self, client):
        """Test getting a non-existent contractor with projects."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.get_with_projects = AsyncMock(return_value=None)
            
            response = await client.get("/api/contractors/999/with-projects")
            
            assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_get_contractor_with_asset_types(self, client, mock_contractor_response):
        """Test getting a contractor with resolved asset types."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.get_with_asset_types = AsyncMock(return_value=mock_contractor_response)
            
            response = await client.get("/api/contractors/1/with-asset-types")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_contractor_with_asset_types_not_found(self, client):
        """Test getting a non-existent contractor with asset types."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.get_with_asset_types = AsyncMock(return_value=None)
            
            response = await client.get("/api/contractors/999/with-asset-types")
            
            assert response.status_code == 404


class TestContractorUpdate:
    """Test cases for PUT /api/contractors/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_contractor_success(self, client, mock_contractor_response):
        """Test successful contractor update."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_contractor_response)
            
            response = await client.put(
                "/api/contractors/1",
                json={
                    "contractor_name": "Updated Contractor",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_update_contractor_not_found(self, client):
        """Test updating a non-existent contractor."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=None)
            
            response = await client.put(
                "/api/contractors/999",
                json={
                    "contractor_name": "Updated Contractor",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Contractor not found"


class TestContractorDelete:
    """Test cases for DELETE /api/contractors/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_contractor_success(self, client):
        """Test successful contractor deletion."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/contractors/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "Contractor deleted successfully"

    @pytest.mark.asyncio
    async def test_delete_contractor_not_found(self, client):
        """Test deleting a non-existent contractor."""
        with patch('app.modules.contractors.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=False)
            
            response = await client.delete("/api/contractors/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Contractor not found"
