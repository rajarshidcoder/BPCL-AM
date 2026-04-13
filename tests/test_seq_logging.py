"""
Tests for SEQ logging configuration.
"""
import os
import pytest


@pytest.fixture
def clean_env():
    """Fixture to save and restore environment variables."""
    old_env = os.environ.copy()
    yield
    os.environ.clear()
    os.environ.update(old_env)


def reload_config():
    """Helper function to reload the config module."""
    import importlib
    import app.core.config
    importlib.reload(app.core.config)
    from app.core.config import settings
    return settings


def test_seq_logging_disabled_by_default(clean_env):
    """Test that SEQ logging is disabled by default."""
    # Set required env vars
    os.environ.clear()
    os.environ["POSTGRES_PASSWORD"] = "test"
    os.environ["SECRET_KEY"] = "test-key"
    
    settings = reload_config()
    
    assert settings.ENABLE_SEQ_LOGGING is False


def test_seq_logging_configuration(clean_env):
    """Test that SEQ logging can be configured via environment variables."""
    # Set required env vars
    os.environ.clear()
    os.environ["POSTGRES_PASSWORD"] = "test"
    os.environ["SECRET_KEY"] = "test-key"
    os.environ["ENABLE_SEQ_LOGGING"] = "true"
    os.environ["SEQ_SERVER_URL"] = "http://seq-server:5341"
    os.environ["SEQ_API_KEY"] = "test-api-key"
    
    settings = reload_config()
    
    assert settings.ENABLE_SEQ_LOGGING is True
    assert settings.SEQ_SERVER_URL == "http://seq-server:5341"
    assert settings.SEQ_API_KEY == "test-api-key"


def test_seq_logging_from_environment(clean_env):
    """Test that SEQ logging configuration is read from environment variables."""
    # Set required env vars
    os.environ.clear()
    os.environ["ENABLE_SEQ_LOGGING"] = "true"
    os.environ["SEQ_SERVER_URL"] = "http://localhost:5341"
    os.environ["POSTGRES_PASSWORD"] = "test"
    os.environ["SECRET_KEY"] = "test-key"
    
    settings = reload_config()
    
    assert settings.ENABLE_SEQ_LOGGING is True
    assert settings.SEQ_SERVER_URL == "http://localhost:5341"

