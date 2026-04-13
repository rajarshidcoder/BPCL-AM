"""
Unit tests for Projects API endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestProjectList:
    """Test cases for GET /api/projects/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_projects_success(self, client, mock_project_response):
        """Test listing all projects."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.list_with_relations = AsyncMock(return_value=[mock_project_response])
            
            response = await client.get("/api/projects/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_projects_empty(self, client):
        """Test listing projects when none exist."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.list_with_relations = AsyncMock(return_value=[])
            
            response = await client.get("/api/projects/")
            
            assert response.status_code == 200
            assert response.json() == []

    @pytest.mark.asyncio
    async def test_list_projects_with_relations(self, client, mock_project_response):
        """Test listing projects with relations."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.list_with_relations = AsyncMock(return_value=[mock_project_response])
            
            response = await client.get("/api/projects/with-relations")
            
            assert response.status_code == 200


class TestProjectCreate:
    """Test cases for POST /api/projects/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_project_success(self, client, sample_project_data, mock_project_response):
        """Test successful project creation."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_project_response)
            
            response = await client.post("/api/projects/", json=sample_project_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["project_name"] == mock_project_response.project_name

    @pytest.mark.asyncio
    async def test_create_project_missing_name(self, client):
        """Test project creation without required project_name."""
        response = await client.post(
            "/api/projects/",
            json={
                "project_description": "Test description",
                "created_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_project_missing_created_by(self, client):
        """Test project creation without created_by."""
        response = await client.post(
            "/api/projects/",
            json={
                "project_name": "Test Project",
                "project_description": "Test description"
            }
        )
        
        assert response.status_code == 422


class TestProjectGetByProjectId:
    """Test cases for GET /api/projects/by-project-id/{project_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_project_by_project_id_success(self, client, mock_project_response):
        """Test getting project by project_id string."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_by_project_id = AsyncMock(return_value=mock_project_response)
            
            response = await client.get("/api/projects/by-project-id/PROJ-001")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_project_by_project_id_not_found(self, client):
        """Test getting project with non-existent project_id."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_by_project_id = AsyncMock(return_value=None)
            
            response = await client.get("/api/projects/by-project-id/INVALID")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Project not found"


class TestProjectGetByContractor:
    """Test cases for GET /api/projects/by-contractor/{contractor_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_projects_by_contractor_success(self, client, mock_project_response):
        """Test getting projects by contractor ID."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_by_contractor = AsyncMock(return_value=[mock_project_response])
            
            response = await client.get("/api/projects/by-contractor/1")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_get_projects_by_contractor_empty(self, client):
        """Test getting projects for contractor with no projects."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_by_contractor = AsyncMock(return_value=[])
            
            response = await client.get("/api/projects/by-contractor/1")
            
            assert response.status_code == 200
            assert response.json() == []


class TestProjectGetByTpiEngineer:
    """Test cases for GET /api/projects/by-tpi-engineer/{tpi_engineer_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_projects_by_tpi_engineer_success(self, client, mock_project_response):
        """Test getting projects by TPI engineer ID."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_by_tpi_engineer = AsyncMock(return_value=[mock_project_response])
            
            response = await client.get("/api/projects/by-tpi-engineer/1")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_get_projects_by_tpi_engineer_empty(self, client):
        """Test getting projects for TPI engineer with no projects."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_by_tpi_engineer = AsyncMock(return_value=[])
            
            response = await client.get("/api/projects/by-tpi-engineer/1")
            
            assert response.status_code == 200
            assert response.json() == []


class TestProjectGetByType:
    """Test cases for GET /api/projects/by-type/{type_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_projects_by_type_success(self, client, mock_project_response):
        """Test getting projects by type ID."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_by_type = AsyncMock(return_value=[mock_project_response])
            
            response = await client.get("/api/projects/by-type/1")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_get_projects_by_type_empty(self, client):
        """Test getting projects for type with no projects."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_by_type = AsyncMock(return_value=[])
            
            response = await client.get("/api/projects/by-type/1")
            
            assert response.status_code == 200
            assert response.json() == []


class TestProjectGet:
    """Test cases for GET /api/projects/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_project_success(self, client, mock_project_response):
        """Test getting a project by ID."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_project_response)
            
            response = await client.get("/api/projects/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_project_response.id

    @pytest.mark.asyncio
    async def test_get_project_not_found(self, client):
        """Test getting a non-existent project."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=None)
            
            response = await client.get("/api/projects/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Project not found"

    @pytest.mark.asyncio
    async def test_get_project_with_relations(self, client, mock_project_response):
        """Test getting a project with all relations."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_with_relations = AsyncMock(return_value=mock_project_response)
            
            response = await client.get("/api/projects/1/with-relations")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_project_with_relations_not_found(self, client):
        """Test getting a non-existent project with relations."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.get_with_relations = AsyncMock(return_value=None)
            
            response = await client.get("/api/projects/999/with-relations")
            
            assert response.status_code == 404


class TestProjectUpdate:
    """Test cases for PUT /api/projects/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_project_success(self, client, mock_project_response):
        """Test successful project update."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_project_response)
            
            response = await client.put(
                "/api/projects/1",
                json={
                    "project_id": "PROJ-001",
                    "project_name": "Updated Project",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_update_project_not_found(self, client):
        """Test updating a non-existent project."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=None)
            
            response = await client.put(
                "/api/projects/999",
                json={
                    "project_id": "PROJ-001",
                    "project_name": "Updated Project",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Project not found"


class TestProjectAssignContractor:
    """Test cases for POST /api/projects/{id}/assign-contractor endpoint."""

    @pytest.mark.asyncio
    async def test_assign_contractor_success(self, client, mock_project_response):
        """Test successful contractor assignment."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.assign_contractor = AsyncMock(return_value=mock_project_response)
            
            response = await client.post(
                "/api/projects/1/assign-contractor",
                json={
                    "contractor_id": 1,
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_assign_contractor_project_not_found(self, client):
        """Test assigning contractor to non-existent project."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.assign_contractor = AsyncMock(return_value=None)
            
            response = await client.post(
                "/api/projects/999/assign-contractor",
                json={
                    "contractor_id": 1,
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Project not found"


class TestProjectAssignTpiEngineer:
    """Test cases for POST /api/projects/{id}/assign-tpi-engineer endpoint."""

    @pytest.mark.asyncio
    async def test_assign_tpi_engineer_success(self, client, mock_project_response):
        """Test successful TPI engineer assignment."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.assign_tpi_engineer = AsyncMock(return_value=mock_project_response)
            
            response = await client.post(
                "/api/projects/1/assign-tpi-engineer",
                json={
                    "tpi_engineer_id": 1,
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_assign_tpi_engineer_project_not_found(self, client):
        """Test assigning TPI engineer to non-existent project."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.assign_tpi_engineer = AsyncMock(return_value=None)
            
            response = await client.post(
                "/api/projects/999/assign-tpi-engineer",
                json={
                    "tpi_engineer_id": 1,
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Project not found"


class TestProjectDelete:
    """Test cases for DELETE /api/projects/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_project_success(self, client):
        """Test successful project deletion."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/projects/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "Project deleted successfully"

    @pytest.mark.asyncio
    async def test_delete_project_not_found(self, client):
        """Test deleting a non-existent project."""
        with patch('app.modules.projects.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=False)
            
            response = await client.delete("/api/projects/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Project not found"
