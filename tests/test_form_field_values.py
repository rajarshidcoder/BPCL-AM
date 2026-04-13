"""
Unit tests for Form Field Values API endpoints.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


class TestFormFieldValueList:
    """Test cases for GET /api/form-field-values/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_field_values_success(self, client, mock_form_field_value_response):
        """Test listing all form field values."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_form_field_value_response])
            
            response = await client.get("/api/form-field-values/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_field_values_empty(self, client):
        """Test listing field values when none exist."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/form-field-values/")
            
            assert response.status_code == 200
            assert response.json() == []

    @pytest.mark.asyncio
    async def test_list_field_values_with_relations(self, client, mock_form_field_value_response):
        """Test listing field values with relations."""
        mock_form_field_value_response.submission = None
        mock_form_field_value_response.form_field = None
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.list_with_relations = AsyncMock(return_value=[mock_form_field_value_response])
            
            response = await client.get("/api/form-field-values/with-relations")
            
            assert response.status_code == 200


class TestFormFieldValueCreate:
    """Test cases for POST /api/form-field-values/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_field_value_success(self, client, sample_form_field_value_data, mock_form_field_value_response):
        """Test successful field value creation."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_form_field_value_response)
            
            response = await client.post("/api/form-field-values/", json=sample_form_field_value_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_form_field_value_response.id

    @pytest.mark.asyncio
    async def test_create_field_value_missing_submission_id(self, client):
        """Test field value creation without required submission_id."""
        response = await client.post(
            "/api/form-field-values/",
            json={
                "form_field_id": 1,
                "value": "Test",
                "submitted_by": 1
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_field_value_missing_form_field_id(self, client):
        """Test field value creation without required form_field_id."""
        response = await client.post(
            "/api/form-field-values/",
            json={
                "submission_id": 1,
                "value": "Test",
                "submitted_by": 1
            }
        )
        
        assert response.status_code == 422


class TestFormFieldValueBulkCreate:
    """Test cases for POST /api/form-field-values/bulk endpoint."""

    @pytest.mark.asyncio
    async def test_bulk_create_field_values_success(self, client, mock_form_field_value_response):
        """Test successful bulk field value creation."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.bulk_create = AsyncMock(return_value=[mock_form_field_value_response])
            
            response = await client.post(
                "/api/form-field-values/bulk",
                json={
                    "submission_id": 1,
                    "submitted_by": 1,
                    "values": [
                        {"form_field_id": 1, "value": "Test", "value_json": {"test": True}}
                    ]
                }
            )
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)


class TestFormFieldValueGetBySubmission:
    """Test cases for GET /api/form-field-values/by-submission/{submission_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_values_by_submission_success(self, client, mock_form_field_value_response):
        """Test getting field values by submission ID."""
        mock_form_field_value_response.submission = None
        mock_form_field_value_response.form_field = None
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.get_by_submission = AsyncMock(return_value=[mock_form_field_value_response])
            
            response = await client.get("/api/form-field-values/by-submission/1")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_get_values_by_submission_empty(self, client):
        """Test getting field values for a submission with no values."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.get_by_submission = AsyncMock(return_value=[])
            
            response = await client.get("/api/form-field-values/by-submission/1")
            
            assert response.status_code == 200
            assert response.json() == []


class TestFormFieldValueGetByField:
    """Test cases for GET /api/form-field-values/by-field/{form_field_id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_values_by_field_success(self, client, mock_form_field_value_response):
        """Test getting field values by form field ID."""
        mock_form_field_value_response.submission = None
        mock_form_field_value_response.form_field = None
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.get_by_field = AsyncMock(return_value=[mock_form_field_value_response])
            
            response = await client.get("/api/form-field-values/by-field/1")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)


class TestFormFieldValueDeleteBySubmission:
    """Test cases for DELETE /api/form-field-values/by-submission/{submission_id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_values_by_submission_success(self, client):
        """Test deleting all field values for a submission."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.delete_by_submission = AsyncMock(return_value=True)
            
            response = await client.delete("/api/form-field-values/by-submission/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "All field values for submission deleted successfully"


class TestFormFieldValueGet:
    """Test cases for GET /api/form-field-values/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_field_value_success(self, client, mock_form_field_value_response):
        """Test getting a field value by ID."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_form_field_value_response)
            
            response = await client.get("/api/form-field-values/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_form_field_value_response.id

    @pytest.mark.asyncio
    async def test_get_field_value_not_found(self, client):
        """Test getting a non-existent field value."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=None)
            
            response = await client.get("/api/form-field-values/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Form field value not found"

    @pytest.mark.asyncio
    async def test_get_field_value_with_relations(self, client, mock_form_field_value_response):
        """Test getting a field value with relations."""
        mock_form_field_value_response.submission = None
        mock_form_field_value_response.form_field = None
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.get_with_relations = AsyncMock(return_value=mock_form_field_value_response)
            
            response = await client.get("/api/form-field-values/1/with-relations")
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_get_field_value_with_relations_not_found(self, client):
        """Test getting a non-existent field value with relations."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.get_with_relations = AsyncMock(return_value=None)
            
            response = await client.get("/api/form-field-values/999/with-relations")
            
            assert response.status_code == 404


class TestFormFieldValueUpdate:
    """Test cases for PUT /api/form-field-values/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_field_value_success(self, client, mock_form_field_value_response):
        """Test successful field value update."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_form_field_value_response)
            
            response = await client.put(
                "/api/form-field-values/1",
                json={
                    "value": "Updated Value"
                }
            )
            
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_update_field_value_not_found(self, client):
        """Test updating a non-existent field value."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=None)
            
            response = await client.put(
                "/api/form-field-values/999",
                json={
                    "value": "Updated Value"
                }
            )
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Form field value not found"


class TestFormFieldValueDelete:
    """Test cases for DELETE /api/form-field-values/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_field_value_success(self, client):
        """Test successful field value deletion."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/form-field-values/1")
            
            assert response.status_code == 200
            assert response.json()["message"] == "Form field value deleted successfully"

    @pytest.mark.asyncio
    async def test_delete_field_value_not_found(self, client):
        """Test deleting a non-existent field value."""
        with patch('app.modules.form_field_values.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=False)
            
            response = await client.delete("/api/form-field-values/999")
            
            assert response.status_code == 404
            assert response.json()["detail"] == "Form field value not found"
