import logging

from fastapi import logger
from pydantic_settings import BaseSettings
from pydantic import field_validator, computed_field,Field
from typing import List, Union, Optional
import json

logger = logging.getLogger(__name__)

class Settings(BaseSettings):
    # Database - Individual components
    DB_HOST: str
    DB_PORT: int
    DB_NAME: str
    DB_USER: str
    POSTGRES_PASSWORD: str
    
    # Optional: Allow override with full DATABASE_URL
    DATABASE_URL: Optional[str] = None
    
    SQL_ECHO: bool
    # Security
    SECRET_KEY: str
    JWT_ALGORITHM: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int
    REFRESH_TOKEN_EXPIRE_DAYS: int
    
    # Environment Settings
    ENVIRONMENT: str
    HIDE_DOCS: bool
    
    # Azure Storage Configuration
    AZURE_STORAGE_CONNECTION_STRING: str
    AZURE_CONTAINER_NAME: str
 
    # SEQ Logging Configuration
    ENABLE_SEQ_LOGGING: bool
    SEQ_SERVER_URL: str
    SEQ_API_KEY: Optional[str] = None
    
    # Rate Limiting
    RATE_LIMIT_ENABLED: bool
    GLOBAL_RATE_LIMIT: str
    
    MAX_UPLOAD_SIZE_BYTES: int
    ALLOWED_UPLOAD_MIME_TYPES: str

    # Document upload limits (overridable without a code deploy)
    DOCUMENT_MAX_FILE_SIZE_MB: int = 2
    DOCUMENT_MAX_FILES_PER_REQUEST: int = 4
    DOCUMENT_SAS_EXPIRY_MINUTES: int = 60
    
    # Client API URLs
    CLIENT_LOGIN_URL: str
    CLIENT_VERIFY_OTP_URL: str
    CLIENT_LOGOUT_URL: str
    CLIENT_LOGOUT_ALL_URL: str
    
    # Azure Service Bus Configuration
    AZURE_SERVICE_BUS_CONNECTION_STRING: str
    AZURE_SERVICE_BUS_QUEUE_NAME: str

    # ONM Webhook Configuration
    ONM_WEBHOOK_URL: Optional[str] = None
    ONM_WEBHOOK_SECRET: Optional[str] = None
    ONM_WEBHOOK_TIMEOUT_SECONDS: int = 10
    ONM_WEBHOOK_MAX_ATTEMPTS: int = 5
    ONM_WEBHOOK_RETRY_INTERVAL_MINUTES: int = 5
    ONM_WEBHOOK_RETRY_BATCH_SIZE: int = 100

    # Haptik Configuration
    HAPTIK_API_KEY: str
    HAPTIK_BOT_ID: str
    HAPTIK_BASE_URL: str
    HAPTIK_SENDER_ID: str
    HAPTIK_SENDER_EMAIL: str
    HAPTIK_ENABLED: bool

    PNG_AUTH_BASE_URL: str
    PNG_ENCRYPTION_KEY: str
    PNG_CLIENT_ID_PLAIN: str
    PNG_CLIENT_SECRET_PLAIN: str

    # PNG - Encrypted (generated at runtime)
    PNG_CLIENT_ID_ENCRYPTED: str = ""
    PNG_CLIENT_SECRET_ENCRYPTED: str = ""

    # Session
    SESSION_TTL: int = 900
    SESSION_REFRESH_THRESHOLD: int = 300

    SESSION_TTL: int = 900
    SESSION_REFRESH_THRESHOLD: int = 300
    # External sync defaults
    EXTERNAL_SYNC_DEFAULT_PASSWORD: str

    # Celery Configuration - using Redis for cross-container communication
    CELERY_BROKER_URL: str = "redis://redis:6379/0"
    CELERY_RESULT_BACKEND: str = "redis://redis:6379/0"
    REDIS_URL: str = "redis://localhost:6379"
    @computed_field
    @property
    def database_url(self) -> str:
        """Build DATABASE_URL from components or use provided URL."""
        if self.DATABASE_URL:
            return self.DATABASE_URL
        return (
            f"postgresql+asyncpg://{self.DB_USER}:{self.POSTGRES_PASSWORD}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )

    def encrypt_credentials(self):
        """Auto-encrypt PNG credentials on startup"""
        from app.modules.utils.png_encrypt import encrypt_password

        try:
            self.PNG_CLIENT_ID_ENCRYPTED = encrypt_password(
                self.PNG_CLIENT_ID_PLAIN,
                self.PNG_ENCRYPTION_KEY
            )
            self.PNG_CLIENT_SECRET_ENCRYPTED = encrypt_password(
                self.PNG_CLIENT_SECRET_PLAIN,
                self.PNG_ENCRYPTION_KEY
            )
            logger.info(" PNG credentials encrypted successfully")
        except Exception as e:
            logger.error(f" Failed to encrypt credentials: {e}")
            raise
    
    # CORS settings - can be set via environment variable as JSON string or comma-separated string
    # Example JSON format: CORS_ORIGINS='["http://localhost:3000", "https://myapp.com"]'
    # Example comma-separated format: CORS_ORIGINS='http://localhost:3000,https://myapp.com'
    # Defaults to empty list if not provided
    CORS_ORIGINS: Union[str, List[str]] = ["*"]
    
    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        """Parse CORS_ORIGINS from JSON string or list."""
        if isinstance(v, str):
            try:
                return json.loads(v)
            except json.JSONDecodeError:
                # If it's a comma-separated string
                return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True,
        extra = "ignore"


settings = Settings()