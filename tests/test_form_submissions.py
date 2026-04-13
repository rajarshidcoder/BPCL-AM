"""
Unit tests for Form Submissions API endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestFormSubmissionList:
    """Test cases for GET /api/form-submissions/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_submissions_success(self, client, mock_form_submission_response):
        """Test listing all form submissions."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_form_submission_response])
            
            response = await client.get("/api/form-submissions/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_submissions_empty(self, client):
        """Test listing submissions when none exist."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/form-submissions/")
            
            assert response.status_code == 200
            assert response.json() == []

    @pytest.mark.asyncio
    async def test_list_submissions_with_relations(self, client, mock_form_submission_response):
        """Test listing submissions with relations."""
        mock_form_submission_response.form = None
        mock_form_submission_response.task = None
        mock_form_submission_response.project = None
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.list_with_relations = AsyncMock(return_value=[mock_form_submission_response])
            
            response = await client.get("/api/form-submissions/with-relations")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_list_submissions_complete(self, client, mock_form_submission_response):
        """Test listing submissions with all relations and values."""
        mock_form_submission_response.form = None
        mock_form_submission_response.task = None
        mock_form_submission_response.project = None
        mock_form_submission_response.field_values = []
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.list_complete = AsyncMock(return_value=[mock_form_submission_response])
            
            response = await client.get("/api/form-submissions/complete")
            
            assert response.status_code == 200


class TestFormSubmissionCreate:
    """Test cases for POST /api/form-submissions/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_submission_success(self, client, sample_form_submission_data, mock_form_submission_response):
        """Test successful form submission creation."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_form_submission_response)
            
            response = await client.post("/api/form-submissions/", json=sample_form_submission_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_form_submission_response.id

    @pytest.mark.asyncio
    async def test_create_submission_missing_form_id(self, client):
        """Test submission creation without required form_id."""
        response = await client.post(
            "/api/form-submissions/",
            json={
                "submitted_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_submission_missing_submitted_by(self, client):
        """Test submission creation without submitted_by."""
        response = await client.post(
            "/api/form-submissions/",
            json={
                "form_id": 1
            }
        )
        
        assert response.status_code == 422


class TestFormSubmissionCreateWithValues:
    """Test cases for POST /api/form-submissions/with-values endpoint."""

    @pytest.mark.asyncio
    async def test_create_submission_with_values_success(self, client, mock_form_submission_response):
        """Test creating submission with field values."""
        mock_form_submission_response.form = None
        mock_form_submission_response.task = None
        mock_form_submission_response.project = None
        mock_form_submission_response.field_values = []
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.create_with_values = AsyncMock(return_value=mock_form_submission_response)
            
            response = await client.post(
                "/api/form-submissions/with-values",
                json={
                    "form_id": 1,
                    "task_id": 1,
                    "project_id": 1,
                    "submitted_by": 1,
                    "field_values": [
                        {"form_field_id": 1, "value": "Test", "value_json": {"test": True}}
                    ]
                }
            )
            
            assert response.status_code == 200


class TestFormSubmissionGetByForm:
    """Test cases for GET /api/form-submissions/by-form/{form_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_submissions_by_form_success(self, client, mock_form_submission_response):
        """Test getting submissions by form ID."""
        mock_form_submission_response.form = None
        mock_form_submission_response.task = None
        mock_form_submission_response.project = None
        mock_form_submission_response.field_values = []
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.get_by_form = AsyncMock(return_value=[mock_form_submission_response])
            
            response = await client.get("/api/form-submissions/by-form/1")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_get_submissions_by_form_empty(self, client):
        """Test getting submissions for a form with no submissions."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.get_by_form = AsyncMock(return_value=[])
            
            response = await client.get("/api/form-submissions/by-form/1")
            
            assert response.status_code == 200
            assert response.json() == []


class TestFormSubmissionGetByProject:
    """Test cases for GET /api/form-submissions/by-project/{project_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_submissions_by_project_success(self, client, mock_form_submission_response):
        """Test getting submissions by project ID."""
        mock_form_submission_response.form = None
        mock_form_submission_response.task = None
        mock_form_submission_response.project = None
        mock_form_submission_response.field_values = []
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.get_by_project = AsyncMock(return_value=[mock_form_submission_response])
            
            response = await client.get("/api/form-submissions/by-project/1")
            
            assert response.status_code == 200


class TestFormSubmissionGetByTask:
    """Test cases for GET /api/form-submissions/by-task/{task_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_submissions_by_task_success(self, client, mock_form_submission_response):
        """Test getting submissions by task ID."""
        mock_form_submission_response.form = None
        mock_form_submission_response.task = None
        mock_form_submission_response.project = None
        mock_form_submission_response.field_values = []
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.get_by_task = AsyncMock(return_value=[mock_form_submission_response])
            
            response = await client.get("/api/form-submissions/by-task/1")
            
            assert response.status_code == 200


class TestFormSubmissionGetByUser:
    """Test cases for GET /api/form-submissions/by-user/{user_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_submissions_by_user_success(self, client, mock_form_submission_response):
        """Test getting submissions by user ID."""
        mock_form_submission_response.form = None
        mock_form_submission_response.task = None
        mock_form_submission_response.project = None
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.get_by_user = AsyncMock(return_value=[mock_form_submission_response])
            
            response = await client.get("/api/form-submissions/by-user/1")
            
            assert response.status_code == 200


class TestFormSubmissionGet:
    """Test cases for GET /api/form-submissions/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_submission_success(self, client, mock_form_submission_response):
        """Test getting a submission by ID."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_form_submission_response)
            
            response = await client.get("/api/form-submissions/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_form_submission_response.id

    @pytest.mark.asyncio
    async def test_get_submission_not_found(self, client):
        """Test getting a non-existent submission."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=None)
            
            response = await client.get("/api/form-submissions/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Form submission not found"

    @pytest.mark.asyncio
    async def test_get_submission_complete(self, client, mock_form_submission_response):
        """Test getting a submission with all relations."""
        mock_form_submission_response.form = None
        mock_form_submission_response.task = None
        mock_form_submission_response.project = None
        mock_form_submission_response.field_values = []
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.get_complete = AsyncMock(return_value=mock_form_submission_response)
            
            response = await client.get("/api/form-submissions/1/complete")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_submission_complete_not_found(self, client):
        """Test getting a non-existent submission complete."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.get_complete = AsyncMock(return_value=None)
            
            response = await client.get("/api/form-submissions/999/complete")
            
            assert response.status_code == 404


class TestFormSubmissionUpdate:
    """Test cases for PUT /api/form-submissions/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_submission_success(self, client, mock_form_submission_response):
        """Test successful submission update."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_form_submission_response)
            
            response = await client.put(
                "/api/form-submissions/1",
                json={
                    "status_id": 2,
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_update_submission_not_found(self, client):
        """Test updating a non-existent submission."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=None)
            
            response = await client.put(
                "/api/form-submissions/999",
                json={
                    "status_id": 2,
                    "updated_by": 1
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Form submission not found"


class TestFormSubmissionDelete:
    """Test cases for DELETE /api/form-submissions/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_submission_success(self, client):
        """Test successful submission deletion."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/form-submissions/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "Form submission deleted successfully"

    @pytest.mark.asyncio
    async def test_delete_submission_not_found(self, client):
        """Test deleting a non-existent submission."""
        with patch('app.modules.form_submissions.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=False)
            
            response = await client.delete("/api/form-submissions/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Form submission not found"
