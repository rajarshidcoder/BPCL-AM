"""
Unit tests for Tasks API endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestTaskList:
    """Test cases for GET /api/tasks/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_tasks_success(self, client, mock_task_response):
        """Test listing all tasks."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_task_response])
            
            response = await client.get("/api/tasks/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_tasks_empty(self, client):
        """Test listing tasks when none exist."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/tasks/")
            
            assert response.status_code == 200
            assert response.json() == []

    @pytest.mark.asyncio
    async def test_list_tasks_with_asset(self, client, mock_task_response):
        """Test listing tasks with their associated assets."""
        mock_task_response.asset = None
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.list_with_asset = AsyncMock(return_value=[mock_task_response])
            
            response = await client.get("/api/tasks/with-asset")
            
            assert response.status_code == 200


class TestTaskCreate:
    """Test cases for POST /api/tasks/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_task_success(self, client, sample_task_data, mock_task_response):
        """Test successful task creation."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_task_response)
            
            response = await client.post("/api/tasks/", json=sample_task_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["task_id"] == mock_task_response.task_id

    @pytest.mark.asyncio
    async def test_create_task_missing_task_id(self, client):
        """Test task creation without required task_id."""
        response = await client.post(
            "/api/tasks/",
            json={
                "task_name": "Test Task",
                "created_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_task_missing_task_name(self, client):
        """Test task creation without required task_name."""
        response = await client.post(
            "/api/tasks/",
            json={
                "task_id": "TASK-001",
                "created_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_task_missing_created_by(self, client):
        """Test task creation without created_by."""
        response = await client.post(
            "/api/tasks/",
            json={
                "task_id": "TASK-001",
                "task_name": "Test Task"
            }
        )
        
        assert response.status_code == 422


class TestTaskGetByAsset:
    """Test cases for GET /api/tasks/by-asset/{asset_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_tasks_by_asset_success(self, client, mock_task_response):
        """Test getting tasks by asset ID."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.get_by_asset_id = AsyncMock(return_value=[mock_task_response])
            
            response = await client.get("/api/tasks/by-asset/1")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_get_tasks_by_asset_empty(self, client):
        """Test getting tasks for an asset with no tasks."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.get_by_asset_id = AsyncMock(return_value=[])
            
            response = await client.get("/api/tasks/by-asset/1")
            
            assert response.status_code == 200
            assert response.json() == []


class TestTaskGet:
    """Test cases for GET /api/tasks/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_task_success(self, client, mock_task_response):
        """Test getting a task by ID."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_task_response)
            
            response = await client.get("/api/tasks/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_task_response.id

    @pytest.mark.asyncio
    async def test_get_task_not_found(self, client):
        """Test getting a non-existent task."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=None)
            
            response = await client.get("/api/tasks/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Task not found"

    @pytest.mark.asyncio
    async def test_get_task_with_asset(self, client, mock_task_response):
        """Test getting a task with its asset."""
        mock_task_response.asset = None
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.get_with_asset = AsyncMock(return_value=mock_task_response)
            
            response = await client.get("/api/tasks/1/with-asset")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_task_with_asset_not_found(self, client):
        """Test getting a non-existent task with asset."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.get_with_asset = AsyncMock(return_value=None)
            
            response = await client.get("/api/tasks/999/with-asset")
            
            assert response.status_code == 404


class TestTaskUpdate:
    """Test cases for PUT /api/tasks/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_task_success(self, client, mock_task_response):
        """Test successful task update."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_task_response)
            
            response = await client.put(
                "/api/tasks/1",
                json={
                    "task_name": "Updated Task",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_update_task_not_found(self, client):
        """Test updating a non-existent task."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=None)
            
            response = await client.put(
                "/api/tasks/999",
                json={
                    "task_name": "Updated Task",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Task not found"


class TestTaskDelete:
    """Test cases for DELETE /api/tasks/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_task_success(self, client):
        """Test successful task deletion."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/tasks/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "Task deleted successfully"

    @pytest.mark.asyncio
    async def test_delete_task_not_found(self, client):
        """Test deleting a non-existent task."""
        with patch('app.modules.tasks.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=False)
            
            response = await client.delete("/api/tasks/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Task not found"
