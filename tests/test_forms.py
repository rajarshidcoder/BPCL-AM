"""
Unit tests for Forms API endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestFormList:
    """Test cases for GET /api/forms/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_forms_success(self, client, mock_form_response):
        """Test listing all forms."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_form_response])
            
            response = await client.get("/api/forms/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_forms_empty(self, client):
        """Test listing forms when none exist."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/forms/")
            
            assert response.status_code == 200
            assert response.json() == []

    @pytest.mark.asyncio
    async def test_list_forms_with_task(self, client, mock_form_response):
        """Test listing forms with task details."""
        mock_form_response.task = None
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.list_with_task = AsyncMock(return_value=[mock_form_response])
            
            response = await client.get("/api/forms/with-task")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_list_forms_with_fields(self, client, mock_form_response):
        """Test listing forms with their fields."""
        mock_form_response.form_fields = []
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.list_with_fields = AsyncMock(return_value=[mock_form_response])
            
            response = await client.get("/api/forms/with-fields")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_list_forms_complete(self, client, mock_form_response):
        """Test listing forms with task and fields."""
        mock_form_response.task = None
        mock_form_response.form_fields = []
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.list_complete = AsyncMock(return_value=[mock_form_response])
            
            response = await client.get("/api/forms/complete")
            
            assert response.status_code == 200


class TestFormCreate:
    """Test cases for POST /api/forms/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_form_success(self, client, sample_form_data, mock_form_response):
        """Test successful form creation."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_form_response)
            
            response = await client.post("/api/forms/", json=sample_form_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["form_name"] == mock_form_response.form_name

    @pytest.mark.asyncio
    async def test_create_form_missing_name(self, client):
        """Test form creation without required form_name."""
        response = await client.post(
            "/api/forms/",
            json={
                "form_description": "Test description",
                "created_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_form_missing_created_by(self, client):
        """Test form creation without created_by."""
        response = await client.post(
            "/api/forms/",
            json={
                "form_name": "Test Form",
                "form_description": "Test description"
            }
        )
        
        assert response.status_code == 422


class TestFormGetByTask:
    """Test cases for GET /api/forms/by-task/{task_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_forms_by_task_success(self, client, mock_form_response):
        """Test getting forms by task ID."""
        mock_form_response.form_fields = []
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.get_by_task = AsyncMock(return_value=[mock_form_response])
            
            response = await client.get("/api/forms/by-task/1")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_get_forms_by_task_empty(self, client):
        """Test getting forms for a task with no forms."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.get_by_task = AsyncMock(return_value=[])
            
            response = await client.get("/api/forms/by-task/1")
            
            assert response.status_code == 200
            assert response.json() == []


class TestFormGet:
    """Test cases for GET /api/forms/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_form_success(self, client, mock_form_response):
        """Test getting a form by ID."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_form_response)
            
            response = await client.get("/api/forms/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_form_response.id

    @pytest.mark.asyncio
    async def test_get_form_not_found(self, client):
        """Test getting a non-existent form."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=None)
            
            response = await client.get("/api/forms/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Form not found"

    @pytest.mark.asyncio
    async def test_get_form_complete(self, client, mock_form_response):
        """Test getting a form with all relations."""
        mock_form_response.task = None
        mock_form_response.form_fields = []
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.get_complete = AsyncMock(return_value=mock_form_response)
            
            response = await client.get("/api/forms/1/complete")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_form_complete_not_found(self, client):
        """Test getting a non-existent form with all relations."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.get_complete = AsyncMock(return_value=None)
            
            response = await client.get("/api/forms/999/complete")
            
            assert response.status_code == 404


class TestFormUpdate:
    """Test cases for PUT /api/forms/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_form_success(self, client, mock_form_response):
        """Test successful form update."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_form_response)
            
            response = await client.put(
                "/api/forms/1",
                json={
                    "form_name": "Updated Form",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_update_form_not_found(self, client):
        """Test updating a non-existent form."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=None)
            
            response = await client.put(
                "/api/forms/999",
                json={
                    "form_name": "Updated Form",
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Form not found"


class TestFormDelete:
    """Test cases for DELETE /api/forms/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_form_success(self, client):
        """Test successful form deletion."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/forms/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "Form deleted successfully"

    @pytest.mark.asyncio
    async def test_delete_form_not_found(self, client):
        """Test deleting a non-existent form."""
        with patch('app.modules.forms.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=False)
            
            response = await client.delete("/api/forms/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Form not found"
