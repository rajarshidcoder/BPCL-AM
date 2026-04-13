"""
Unit tests for Authentication API endpoints.
"""
import os
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

TEST_USER_EMAIL = os.getenv("TEST_USER_EMAIL", "test@example.com")
TEST_USER_PASSWORD = os.getenv("TEST_USER_PASSWORD", "testpassword123")
TEST_GENERIC_PASSWORD = os.getenv("TEST_GENERIC_PASSWORD", "password123")
TEST_INVALID_PASSWORD = os.getenv("TEST_INVALID_PASSWORD", "wrongpassword")


class TestAuthLogin:
    """Test cases for POST /api/auth/login endpoint."""

    @pytest.mark.asyncio
    async def test_login_success(self, client, mock_user_response):
        """Test successful login with valid credentials."""
        with patch('app.modules.auth.service.UserService') as MockUserService:
            mock_service = MockUserService.return_value
            mock_service.get_by_email = AsyncMock(return_value=mock_user_response)
            
            with patch('app.modules.auth.service.verify_password', return_value=True):
                with patch('app.modules.auth.service.create_access_token', return_value="test_token"):
                    response = await client.post(
                        "/api/auth/login",
                        json={
                            "email": TEST_USER_EMAIL,
                            "password": TEST_USER_PASSWORD
                        }
                    )
                    
                    assert response.status_code == 200
                    data = response.json()
                    assert "access_token" in data
                    assert data["token_type"] == "bearer"

    @pytest.mark.asyncio
    async def test_login_invalid_email(self, client):
        """Test login with non-existent email."""
        with patch('app.modules.auth.service.UserService') as MockUserService:
            mock_service = MockUserService.return_value
            mock_service.get_by_email = AsyncMock(return_value=None)
            
            response = await client.post(
                "/api/auth/login",
                json={
                    "email": "nonexistent@example.com",
                    "password": TEST_GENERIC_PASSWORD
                }
            )
            
            assert response.status_code == 400
            assert response.json()["detail"] == "Invalid credentials"

    @pytest.mark.asyncio
    async def test_login_invalid_password(self, client, mock_user_response):
        """Test login with incorrect password."""
        with patch('app.modules.auth.service.UserService') as MockUserService:
            mock_service = MockUserService.return_value
            mock_service.get_by_email = AsyncMock(return_value=mock_user_response)
            
            with patch('app.modules.auth.service.verify_password', return_value=False):
                response = await client.post(
                    "/api/auth/login",
                    json={
                        "email": TEST_USER_EMAIL,
                        "password": TEST_INVALID_PASSWORD
                    }
                )
                
                assert response.status_code == 400
                assert response.json()["detail"] == "Invalid credentials"

    @pytest.mark.asyncio
    async def test_login_invalid_email_format(self, client):
        """Test login with invalid email format."""
        response = await client.post(
            "/api/auth/login",
            json={
                "email": "invalid-email",
                "password": TEST_GENERIC_PASSWORD
            }
        )
        
        assert response.status_code == 422  # Validation error

    @pytest.mark.asyncio
    async def test_login_missing_fields(self, client):
        """Test login with missing required fields."""
        response = await client.post(
            "/api/auth/login",
            json={}
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_login_missing_password(self, client):
        """Test login with missing password."""
        response = await client.post(
            "/api/auth/login",
            json={"email": TEST_USER_EMAIL}
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_login_missing_email(self, client):
        """Test login with missing email."""
        response = await client.post(
            "/api/auth/login",
            json={"password": TEST_GENERIC_PASSWORD}
        )
        
        assert response.status_code == 422
