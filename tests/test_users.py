"""
Unit tests for Users API endpoints.
"""
import os
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

TEST_USER_EMAIL = os.getenv("TEST_USER_EMAIL", "test@example.com")
TEST_GENERIC_PASSWORD = os.getenv("TEST_GENERIC_PASSWORD", "password123")
TEST_USER_FULL_NAME = os.getenv("TEST_USER_FULL_NAME", "Test User")


class TestUserCreate:
    """Test cases for POST /api/users/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_user_success(self, client, sample_user_data, mock_user_response):
        """Test successful user creation."""
        with patch('app.modules.users.router.UserService') as MockUserService:
            mock_service = MockUserService.return_value
            mock_service.get_by_email = AsyncMock(return_value=None)
            mock_service.create_user = AsyncMock(return_value=mock_user_response)
            
            response = await client.post(
                "/api/users/",
                json=sample_user_data
            )
            
            assert response.status_code == 200
            data = response.json()
            assert data["email"] == mock_user_response.email
            assert data["full_name"] == mock_user_response.full_name

    @pytest.mark.asyncio
    async def test_create_user_duplicate_email(self, client, sample_user_data, mock_user_response):
        """Test user creation with existing email."""
        with patch('app.modules.users.router.UserService') as MockUserService:
            mock_service = MockUserService.return_value
            mock_service.get_by_email = AsyncMock(return_value=mock_user_response)
            
            response = await client.post(
                "/api/users/",
                json=sample_user_data
            )
            
            assert response.status_code == 400
            assert response.json()["detail"] == "Email already registered"

    @pytest.mark.asyncio
    async def test_create_user_invalid_email(self, client):
        """Test user creation with invalid email format."""
        response = await client.post(
            "/api/users/",
            json={
                "email": "invalid-email",
                "password": TEST_GENERIC_PASSWORD,
                "full_name": TEST_USER_FULL_NAME
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_user_missing_password(self, client):
        """Test user creation without password."""
        response = await client.post(
            "/api/users/",
            json={
                "email": TEST_USER_EMAIL,
                "full_name": TEST_USER_FULL_NAME
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_user_missing_email(self, client):
        """Test user creation without email."""
        response = await client.post(
            "/api/users/",
            json={
                "password": TEST_GENERIC_PASSWORD,
                "full_name": TEST_USER_FULL_NAME
            }
        )
        
        assert response.status_code == 422


class TestUserList:
    """Test cases for GET /api/users/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_users_success(self, client, mock_user_response):
        """Test listing all users."""
        with patch('app.modules.users.router.UserService') as MockUserService:
            mock_service = MockUserService.return_value
            mock_service.list_users = AsyncMock(return_value=[mock_user_response])
            
            response = await client.get("/api/users/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_users_empty(self, client):
        """Test listing users when no users exist."""
        with patch('app.modules.users.router.UserService') as MockUserService:
            mock_service = MockUserService.return_value
            mock_service.list_users = AsyncMock(return_value=[])
            
            response = await client.get("/api/users/")
            
            assert response.status_code == 200
            data = response.json()
            assert data == []
