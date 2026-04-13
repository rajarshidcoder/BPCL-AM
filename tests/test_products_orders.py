"""
Unit tests for Products and Orders API endpoints.

NOTE: These endpoints are NOT currently included in the main API router.
These tests are marked as skipped until the endpoints are enabled.
"""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch


# Skip all tests in this module - products and orders are not included in api_router
pytestmark = pytest.mark.skip(reason="Products and Orders endpoints are not currently enabled in the API router")


class TestProductList:
    """Test cases for GET /api/products/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_products_success(self, client, mock_product_response):
        """Test listing all products."""
        with patch('app.modules.products.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_product_response])
            
            response = await client.get("/api/products/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_products_empty(self, client):
        """Test listing products when none exist."""
        with patch('app.modules.products.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/products/")
            
            assert response.status_code == 200
            assert response.json() == []


class TestProductCreate:
    """Test cases for POST /api/products/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_product_success(self, client, sample_product_data, mock_product_response):
        """Test successful product creation."""
        with patch('app.modules.products.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_product_response)
            
            response = await client.post("/api/products/", json=sample_product_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["name"] == mock_product_response.name

    @pytest.mark.asyncio
    async def test_create_product_missing_name(self, client):
        """Test product creation without required name."""
        response = await client.post(
            "/api/products/",
            json={
                "price": 100
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_product_missing_price(self, client):
        """Test product creation without required price."""
        response = await client.post(
            "/api/products/",
            json={
                "name": "Test Product"
            }
        )
        
        assert response.status_code == 422


class TestProductGet:
    """Test cases for GET /api/products/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_product_success(self, client, mock_product_response):
        """Test getting a product by ID."""
        with patch('app.modules.products.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_product_response)
            
            response = await client.get("/api/products/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_product_response.id


class TestProductUpdate:
    """Test cases for PUT /api/products/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_product_success(self, client, mock_product_response):
        """Test successful product update."""
        with patch('app.modules.products.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_product_response)
            
            response = await client.put(
                "/api/products/1",
                json={
                    "name": "Updated Product",
                    "price": 150
                }
            )
            
            assert response.status_code == 200


class TestProductDelete:
    """Test cases for DELETE /api/products/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_product_success(self, client):
        """Test successful product deletion."""
        with patch('app.modules.products.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/products/1")
            
            assert response.status_code == 200


# ============ Order Tests ============

class TestOrderList:
    """Test cases for GET /api/orders/ endpoint."""

    @pytest.mark.asyncio
    async def test_list_orders_success(self, client, mock_order_response):
        """Test listing all orders."""
        with patch('app.modules.orders.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[mock_order_response])
            
            response = await client.get("/api/orders/")
            
            assert response.status_code == 200
            data = response.json()
            assert isinstance(data, list)

    @pytest.mark.asyncio
    async def test_list_orders_empty(self, client):
        """Test listing orders when none exist."""
        with patch('app.modules.orders.router.service') as mock_service:
            mock_service.list = AsyncMock(return_value=[])
            
            response = await client.get("/api/orders/")
            
            assert response.status_code == 200
            assert response.json() == []


class TestOrderCreate:
    """Test cases for POST /api/orders/ endpoint."""

    @pytest.mark.asyncio
    async def test_create_order_success(self, client, sample_order_data, mock_order_response):
        """Test successful order creation."""
        with patch('app.modules.orders.router.service') as mock_service:
            mock_service.create = AsyncMock(return_value=mock_order_response)
            
            response = await client.post("/api/orders/", json=sample_order_data)
            
            assert response.status_code == 200
            data = response.json()
            assert data["product_id"] == mock_order_response.product_id

    @pytest.mark.asyncio
    async def test_create_order_missing_product_id(self, client):
        """Test order creation without required product_id."""
        response = await client.post(
            "/api/orders/",
            json={
                "quantity": 5
            }
        )
        
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_order_missing_quantity(self, client):
        """Test order creation without required quantity."""
        response = await client.post(
            "/api/orders/",
            json={
                "product_id": 1
            }
        )
        
        assert response.status_code == 422


class TestOrderGet:
    """Test cases for GET /api/orders/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_get_order_success(self, client, mock_order_response):
        """Test getting an order by ID."""
        with patch('app.modules.orders.router.service') as mock_service:
            mock_service.get = AsyncMock(return_value=mock_order_response)
            
            response = await client.get("/api/orders/1")
            
            assert response.status_code == 200
            data = response.json()
            assert data["id"] == mock_order_response.id


class TestOrderUpdate:
    """Test cases for PUT /api/orders/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_update_order_success(self, client, mock_order_response):
        """Test successful order update."""
        with patch('app.modules.orders.router.service') as mock_service:
            mock_service.update = AsyncMock(return_value=mock_order_response)
            
            response = await client.put(
                "/api/orders/1",
                json={
                    "product_id": 1,
                    "quantity": 10
                }
            )
            
            assert response.status_code == 200


class TestOrderDelete:
    """Test cases for DELETE /api/orders/{id} endpoint."""

    @pytest.mark.asyncio
    async def test_delete_order_success(self, client):
        """Test successful order deletion."""
        with patch('app.modules.orders.router.service') as mock_service:
            mock_service.delete = AsyncMock(return_value=True)
            
            response = await client.delete("/api/orders/1")
            
            assert response.status_code == 200
