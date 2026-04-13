"""
Test configuration and fixtures for the Asset Management API.
Uses pytest-asyncio for async test support.
"""
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# Load test environment variables from .testenv file
testenv_path = Path(__file__).parent.parent / ".testenv"
if testenv_path.exists():
    load_dotenv(testenv_path)

# Set test environment variables BEFORE importing any app modules
os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ["SECRET_KEY"] = os.getenv("TEST_SECRET_KEY", "test-secret-key-for-unit-testing-only")
os.environ["JWT_ALGORITHM"] = os.getenv("TEST_JWT_ALGORITHM", "HS256")
os.environ["ACCESS_TOKEN_EXPIRE_MINUTES"] = os.getenv("TEST_ACCESS_TOKEN_EXPIRE_MINUTES", "120")
os.environ["POSTGRES_PASSWORD"] = os.getenv("TEST_POSTGRES_PASSWORD", "test-password")
os.environ["ENABLE_SEQ_LOGGING"] = os.getenv("TEST_ENABLE_SEQ_LOGGING", "false")
os.environ["AZURE_CONTAINER_NAME"] = os.getenv("TEST_AZURE_CONTAINER_NAME", "test-container")
os.environ["CORS_ORIGINS"] = os.getenv("TEST_CORS_ORIGINS", '["http://localhost:3000"]')

import pytest
import asyncio
from typing import AsyncGenerator, Generator
from unittest.mock import AsyncMock, MagicMock, patch
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

from app.main import app
from app.core.database import get_db, Base


# Use SQLite for testing (in-memory)
TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:")


@pytest.fixture(scope="session")
def event_loop() -> Generator:
    """Create an event loop for the test session."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="function")
async def test_engine():
    """Create a test database engine."""
    engine = create_async_engine(
        TEST_DATABASE_URL,
        echo=False,
        future=True,
    )
    
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    
    yield engine
    
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    
    await engine.dispose()


@pytest.fixture(scope="function")
async def db_session(test_engine) -> AsyncGenerator[AsyncSession, None]:
    """Create a test database session."""
    async_session = async_sessionmaker(
        test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    
    async with async_session() as session:
        yield session
        await session.rollback()


@pytest.fixture(scope="function")
def mock_db_session() -> AsyncMock:
    """Create a mock database session for unit testing."""
    session = AsyncMock(spec=AsyncSession)
    session.execute = AsyncMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    session.add = MagicMock()
    session.rollback = AsyncMock()
    return session


@pytest.fixture(scope="function")
async def client(mock_db_session) -> AsyncGenerator[AsyncClient, None]:
    """Create an async test client with mocked database."""
    
    async def override_get_db():
        yield mock_db_session
    
    app.dependency_overrides[get_db] = override_get_db
    
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    
    app.dependency_overrides.clear()


# ============ Test Data Fixtures ============

@pytest.fixture
def sample_user_data():
    """Sample user data for testing."""
    return {
        "email": os.getenv("TEST_USER_EMAIL", "test@example.com"),
        "password": os.getenv("TEST_USER_PASSWORD", "testpassword123"),
        "full_name": os.getenv("TEST_USER_FULL_NAME", "Test User")
    }


@pytest.fixture
def sample_status_data():
    """Sample status data for testing."""
    return {
        "status_name": "Active",
        "status_description": "Active status",
        "created_by": 1
    }


@pytest.fixture
def sample_asset_data():
    """Sample asset data for testing."""
    return {
        "asset_name": "Test Asset",
        "asset_description": "Test asset description",
        "lat": "40.7128",
        "long": "-74.0060",
        "city": "New York",
        "state": "NY",
        "pincode": "10001",
        "status_id": 1,
        "created_by": 1
    }


@pytest.fixture
def sample_task_data():
    """Sample task data for testing."""
    return {
        "task_id": "TASK-001",
        "task_name": "Test Task",
        "task_description": "Test task description",
        "asset_id": 1,
        "status_id": 1,
        "created_by": 1
    }


@pytest.fixture
def sample_contractor_data():
    """Sample contractor data for testing."""
    return {
        "contractor_name": os.getenv("TEST_CONTRACTOR_NAME", "Test Contractor"),
        "company_name": os.getenv("TEST_CONTRACTOR_COMPANY", "Test Company"),
        "mobile_number": os.getenv("TEST_CONTRACTOR_MOBILE", "1234567890"),
        "email": os.getenv("TEST_CONTRACTOR_EMAIL", "contractor@test.com"),
        "city": "New York",
        "state": "NY",
        "pincode": "10001",
        "status_id": 1,
        "created_by": 1
    }


@pytest.fixture
def sample_tpi_engineer_data():
    """Sample TPI engineer data for testing."""
    return {
        "engineer_name": os.getenv("TEST_ENGINEER_NAME", "Test Engineer"),
        "company_name": os.getenv("TEST_ENGINEER_COMPANY", "Test Engineering Co"),
        "mobile_number": os.getenv("TEST_ENGINEER_MOBILE", "0987654321"),
        "email": os.getenv("TEST_ENGINEER_EMAIL", "engineer@test.com"),
        "city": "Los Angeles",
        "state": "CA",
        "pincode": "90001",
        "status_id": 1,
        "created_by": 1
    }


@pytest.fixture
def sample_project_data():
    """Sample project data for testing."""
    return {
        "project_name": "Test Project",
        "project_description": "Test project description",
        "type_id": 1,
        "contractor_id": 1,
        "tpi_engineer_id": 1,
        "city": "Chicago",
        "state": "IL",
        "pincode": "60601",
        "status_id": 1,
        "created_by": 1
    }


@pytest.fixture
def sample_form_data():
    """Sample form data for testing."""
    return {
        "form_name": "Test Form",
        "form_description": "Test form description",
        "form_version": "1.0",
        "task_id": 1,
        "created_by": 1
    }


@pytest.fixture
def sample_form_field_data():
    """Sample form field data for testing."""
    return {
        "form_id": 1,
        "form_field_name": "test_field",
        "form_field_label": "Test Field",
        "form_field_type": 1,
        "is_required": True,
        "order": 1,
        "created_by": 1
    }


@pytest.fixture
def sample_form_submission_data():
    """Sample form submission data for testing."""
    return {
        "form_id": 1,
        "task_id": 1,
        "project_id": 1,
        "status_id": 1,
        "submitted_by": 1
    }


@pytest.fixture
def sample_form_field_value_data():
    """Sample form field value data for testing."""
    return {
        "submission_id": 1,
        "form_field_id": 1,
        "value": "Test Value",
        "value_json": {"key": "value"},
        "submitted_by": 1
    }


@pytest.fixture
def sample_product_data():
    """Sample product data for testing."""
    return {
        "name": "Test Product",
        "price": 100
    }


@pytest.fixture
def sample_order_data():
    """Sample order data for testing."""
    return {
        "product_id": 1,
        "quantity": 5
    }


# ============ Mock Response Fixtures ============

@pytest.fixture
def mock_user_response():
    """Mock user response object."""
    mock = MagicMock()
    mock.id = 1
    mock.email = os.getenv("TEST_USER_EMAIL", "test@example.com")
    mock.full_name = os.getenv("TEST_USER_FULL_NAME", "Test User")
    mock.is_active = True
    mock.hashed_password = os.getenv("TEST_MOCK_PASSWORD_HASH", "$2b$12$test_hash")
    return mock


@pytest.fixture
def mock_status_response():
    """Mock status response object."""
    mock = MagicMock()
    mock.id = 1
    mock.status_name = "Active"
    mock.status_description = "Active status"
    mock.created_date = "2025-01-01 00:00:00"
    mock.updated_date = None
    mock.is_active = 1
    mock.is_deleted = 0
    mock.creator = None
    mock.updater = None
    return mock


@pytest.fixture
def mock_asset_response():
    """Mock asset response object."""
    mock = MagicMock()
    mock.id = 1
    mock.asset_name = "Test Asset"
    mock.asset_description = "Test description"
    mock.lat = "40.7128"
    mock.long = "-74.0060"
    mock.city = "New York"
    mock.state = "NY"
    mock.pincode = "10001"
    mock.status_id = 1
    mock.is_active = 1
    mock.is_deleted = 0
    mock.created_date = "2025-01-01 00:00:00"
    mock.updated_date = None
    mock.status = None
    mock.creator = None
    mock.updater = None
    mock.tasks = []
    return mock


@pytest.fixture
def mock_task_response():
    """Mock task response object."""
    mock = MagicMock()
    mock.id = 1
    mock.task_id = "TASK-001"
    mock.task_name = "Test Task"
    mock.task_description = "Test description"
    mock.asset_id = 1
    mock.status_id = 1
    mock.is_active = 1
    mock.is_deleted = 0
    mock.created_date = "2025-01-01 00:00:00"
    mock.updated_date = None
    mock.status = None
    mock.creator = None
    mock.updater = None
    mock.asset = None
    return mock


@pytest.fixture
def mock_contractor_response():
    """Mock contractor response object."""
    mock = MagicMock()
    mock.id = 1
    mock.contractor_name = os.getenv("TEST_CONTRACTOR_NAME", "Test Contractor")
    mock.company_name = os.getenv("TEST_CONTRACTOR_COMPANY", "Test Company")
    mock.mobile_number = os.getenv("TEST_CONTRACTOR_MOBILE", "1234567890")
    mock.email = os.getenv("TEST_CONTRACTOR_EMAIL", "contractor@test.com")
    mock.type_ids = None
    mock.geo_area = None
    mock.address = None
    mock.city = "New York"
    mock.state = "NY"
    mock.pincode = "10001"
    mock.status_id = 1
    mock.is_active = 1
    mock.is_deleted = 0
    mock.created_date = "2025-01-01 00:00:00"
    mock.updated_date = None
    mock.status = None
    mock.creator = None
    mock.updater = None
    mock.projects = []
    return mock


@pytest.fixture
def mock_tpi_engineer_response():
    """Mock TPI engineer response object."""
    mock = MagicMock()
    mock.id = 1
    mock.engineer_name = os.getenv("TEST_ENGINEER_NAME", "Test Engineer")
    mock.company_name = os.getenv("TEST_ENGINEER_COMPANY", "Test Engineering Co")
    mock.mobile_number = os.getenv("TEST_ENGINEER_MOBILE", "0987654321")
    mock.email = os.getenv("TEST_ENGINEER_EMAIL", "engineer@test.com")
    mock.type_ids = None
    mock.geo_area = None
    mock.address = None
    mock.city = "Los Angeles"
    mock.state = "CA"
    mock.pincode = "90001"
    mock.status_id = 1
    mock.is_active = 1
    mock.is_deleted = 0
    mock.created_date = "2025-01-01 00:00:00"
    mock.updated_date = None
    mock.status = None
    mock.creator = None
    mock.updater = None
    mock.projects = []
    return mock


@pytest.fixture
def mock_project_response():
    """Mock project response object."""
    mock = MagicMock()
    mock.id = 1
    mock.project_id = "PROJ-001"
    mock.project_name = "Test Project"
    mock.project_description = "Test description"
    mock.type_id = 1
    mock.contractor_id = 1
    mock.tpi_engineer_id = 1
    mock.location = None
    mock.latitude = None
    mock.longitude = None
    mock.address = None
    mock.city = "Chicago"
    mock.state = "IL"
    mock.pincode = "60601"
    mock.start_date = None
    mock.end_date = None
    mock.status_id = 1
    mock.is_active = 1
    mock.is_deleted = 0
    mock.created_date = "2025-01-01 00:00:00"
    mock.updated_date = None
    mock.asset_type = None
    mock.contractor = None
    mock.tpi_engineer = None
    mock.status = None
    mock.creator = None
    mock.updater = None
    return mock


@pytest.fixture
def mock_form_response():
    """Mock form response object."""
    mock = MagicMock()
    mock.id = 1
    mock.form_name = "Test Form"
    mock.form_description = "Test description"
    mock.form_version = "1.0"
    mock.task_id = 1
    mock.is_active = 1
    mock.is_deleted = 0
    mock.created_date = "2025-01-01 00:00:00"
    mock.updated_date = None
    mock.creator = None
    mock.updater = None
    mock.task = None
    mock.form_fields = []
    return mock


@pytest.fixture
def mock_form_field_response():
    """Mock form field response object."""
    mock = MagicMock()
    mock.id = 1
    mock.form_id = 1
    mock.form_field_name = "test_field"
    mock.form_field_label = "Test Field"
    mock.form_field_type = 1
    mock.is_required = True
    mock.order = 1
    mock.field_metadata = None
    mock.is_active = 1
    mock.is_deleted = 0
    mock.created_date = "2025-01-01 00:00:00"
    mock.updated_date = None
    mock.creator = None
    mock.updater = None
    mock.form = None
    return mock


@pytest.fixture
def mock_form_submission_response():
    """Mock form submission response object."""
    mock = MagicMock()
    mock.id = 1
    mock.form_id = 1
    mock.task_id = 1
    mock.project_id = 1
    mock.status_id = 1
    mock.is_active = 1
    mock.is_deleted = 0
    mock.created_date = "2025-01-01 00:00:00"
    mock.updated_date = None
    mock.submitted_by = None
    mock.updated_by = None
    mock.form = None
    mock.task = None
    mock.project = None
    mock.field_values = []
    return mock


@pytest.fixture
def mock_form_field_value_response():
    """Mock form field value response object."""
    mock = MagicMock()
    mock.id = 1
    mock.submission_id = 1
    mock.form_field_id = 1
    mock.value = "Test Value"
    mock.value_json = {"key": "value"}
    mock.submitted_by = 1
    mock.submission = None
    mock.form_field = None
    return mock


@pytest.fixture
def mock_product_response():
    """Mock product response object."""
    mock = MagicMock()
    mock.id = 1
    mock.name = "Test Product"
    mock.price = 100
    return mock


@pytest.fixture
def mock_order_response():
    """Mock order response object."""
    mock = MagicMock()
    mock.id = 1
    mock.product_id = 1
    mock.quantity = 5
    mock.product = None
    return mock
