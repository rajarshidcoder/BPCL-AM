"""Swagger/OpenAPI configuration for Asset Management API."""

from fastapi.openapi.utils import get_openapi
from app.core.config import settings


# API Version Configuration
API_VERSION = "1.0.0"

# Determine environment-based versioning (reads from settings.ENVIRONMENT or .env)
ENVIRONMENT = settings.ENVIRONMENT.lower() if hasattr(settings, 'ENVIRONMENT') else "production"

VERSION_MAPPING = {
    "development": "-dev",
    "dev": "-dev",
    "uat": "-uat",
    "staging": "-staging",
    "production": "",
    "prod": "",
}

VERSION_SUFFIX = VERSION_MAPPING.get(ENVIRONMENT, "")
FULL_VERSION = f"{API_VERSION}{VERSION_SUFFIX}"

ENVIRONMENT_CONFIG = {
    "development": {"label": "Development", "emoji": ""},
    "dev": {"label": "Development", "emoji": ""},
    "uat": {"label": "UAT", "emoji": ""},
    "staging": {"label": "Staging", "emoji": ""},
    "production": {"label": "Production", "emoji": ""},
    "prod": {"label": "Production", "emoji": ""},
}

ENV_CONFIG = ENVIRONMENT_CONFIG.get(ENVIRONMENT, {"label": "Unknown", "emoji": ""})
ENVIRONMENT_LABEL = ENV_CONFIG["label"]
RATE_LIMIT_ENABLED = settings.RATE_LIMIT_ENABLED
GLOBAL_RATE_LIMIT = settings.GLOBAL_RATE_LIMIT

# Swagger UI Parameters
SWAGGER_UI_PARAMETERS = {
    "displayOperationId": True,
    "filter": True,
    "showExtensions": True,
    "docExpansion": "list"
}

# FastAPI Configuration
FASTAPI_CONFIG = {
    "title": "Asset Management API",
    "description": "API for Asset Management System",
    "version": FULL_VERSION,
    "docs_url": "/docs",
    "redoc_url": "/redoc",
    "openapi_url": "/openapi.json",
    "root_path": "/api",
    "redirect_slashes": False,
    "swagger_ui_parameters": SWAGGER_UI_PARAMETERS
}


def get_server_config():
    """Get server configuration based on environment."""
    server_descriptions = {
        "development": "Development Server",
        "dev": "Development Server",
        "uat": "User Acceptance Testing Server",
        "staging": "Staging Server",
        "production": "Production Server",
        "prod": "Production Server",
    }
    description = server_descriptions.get(ENVIRONMENT, "API Server")
    return [{"url": "/api", "description": description}]


def get_openapi_info():
    """Get OpenAPI info configuration with enhanced details."""
    rate_limiting_status = "active" if RATE_LIMIT_ENABLED else "disabled"
    rate_limit_summary = GLOBAL_RATE_LIMIT if RATE_LIMIT_ENABLED else "disabled"
    base_description = f"""Comprehensive API for Asset Management System with real-time project tracking and workflow management.

## Key Features
- **Authentication**: JWT Bearer tokens and OAuth2 password flow
- **Real-time Updates**: WebSocket support for live project updates
- **Multi-environment**: Supports Development, UAT, Staging, and Production
- **Rate Limiting**: Global default limit ({rate_limit_summary})
- **Security**: HTTPS enforced, CORS enabled, rate limiting {rate_limiting_status}

## Authentication Methods
1. **Bearer Token** (Recommended): Add token to Authorization header
   - Format: `Authorization: Bearer <your_jwt_token>`
   - Obtain from: `/api/auth/token`

2. **OAuth2 Password Flow**: Email and password authentication
   - Endpoint: `/api/auth/token`
   - Supported grant types: password

## Rate Limiting
- Global limit: {rate_limit_summary}
- Per-endpoint limits: Optional, only when explicitly configured with route decorators
- Rate limit headers included in responses

## Response Format
All responses follow consistent JSON structure:
- Successful responses: HTTP 2xx with data
- Client errors: HTTP 4xx with error details
- Server errors: HTTP 5xx with error ID for support
"""
    
    return {
        "title": "Asset Management API",
        "version": FULL_VERSION,
        "description": base_description,
        # Standard OpenAPI extensions
        "x-api-version": API_VERSION,
        "x-api-version-full": FULL_VERSION,
        "x-environment": ENVIRONMENT,
        "x-environment-label": ENVIRONMENT_LABEL,
        "x-api-id": "asset-management-api",
        "x-api-maturity": "stable",
        "x-api-status": "active",

        # Performance & Limits
        "x-rate-limit": rate_limit_summary,
        "x-expected-response-time": "< 500ms",
        "x-uptime-sla": "99.9% (Production)",
        
        # Release & Versioning
        "x-release-date": "2026-03-17",
        "x-api-deprecation-policy": "6 months notice for breaking changes",
        
        # Changelog with detailed information
        "x-changelog": {
            "1.0.0": {
                "date": "2026-03-17",
                "status": "Stable",
                "maturity": "Production Ready",
                "breaking_changes": False,
                "features": [
                    "Core project management endpoints",
                    "Asset tracking and management",
                    "Real-time project workflow updates",
                    "Multi-role authorization system"
                ],
                "security_updates": [
                    "JWT Bearer token authentication",
                    "OAuth2 password flow",
                    "HTTPS enforcement",
                    "CORS protection",
                    "Rate limiting enabled"
                ],
                "improvements": [
                    "Environment-specific API versioning",
                    "Comprehensive error handling",
                    "Request/Response logging",
                    "Performance monitoring"
                ],
                "known_issues": []
            }
        }
    }


def custom_openapi(app):
    """
    Generate custom OpenAPI schema with environment-specific settings.
    
    Args:
        app: FastAPI application instance
        
    Returns:
        dict: OpenAPI schema
    """
    if app.openapi_schema:
        return app.openapi_schema

    openapi_schema = get_openapi(
        title="Asset Management API",
        version=FULL_VERSION,
        description=f"API for Asset Management System ({ENVIRONMENT_LABEL})",
        routes=app.routes,
    )

    # Force Azure API Management compatible version
    openapi_schema["openapi"] = "3.0.3"

    # Server configurations with environment labels
    openapi_schema["servers"] = get_server_config()

    # Add API Version Information
    openapi_schema["info"] = get_openapi_info()

    # Initialize components if not present
    if "components" not in openapi_schema:
        openapi_schema["components"] = {}
    
    if "securitySchemes" not in openapi_schema["components"]:
        openapi_schema["components"]["securitySchemes"] = {}
    
    # Remove auto-generated schemes to avoid duplicates
    # (we'll define them manually below)
    openapi_schema["components"]["securitySchemes"].clear()
    
    # Add OAuth2 Password Flow (Email/Password)
    openapi_schema["components"]["securitySchemes"]["oauth2"] = {
        "type": "oauth2",
        "flows": {
            "password": {
                "tokenUrl": "api/auth/token",
                "scopes": {}
            }
        },
        "description": "OAuth2 password flow authentication using email and password"
    }

    # Add Bearer Token Authentication Scheme (HTTP Bearer)
    openapi_schema["components"]["securitySchemes"]["bearerAuth"] = {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": "JWT Bearer token for authentication. Add token in the header: Authorization: Bearer <token>"
    }

    # Apply both auth methods globally to all endpoints
    openapi_schema["security"] = [
        {"oauth2": []},      # Allow OAuth2 password flow
        {"bearerAuth": []}   # Allow Bearer token
    ]


    # Add tags with descriptions for endpoint organization
    openapi_schema["tags"] = [
        {
            "name": "Health",
            "description": "System health check endpoints"
        },
        {
            "name": "auth",
            "description": "User authentication and token management"
        },
        {
            "name": "assets",
            "description": "Asset management operations"
        },
        {
            "name": "projects",
            "description": "Project management and tracking"
        },
        {
            "name": "users",
            "description": "User management and profiles"
        }
    ]

    # Apply security to each individual endpoint/path
    if "paths" in openapi_schema:
        for path, methods in openapi_schema["paths"].items():
            for method, operation in methods.items():
                # Skip non-operation keys like "parameters"
                if method not in ["get", "post", "put", "delete", "patch", "options", "head", "trace"]:
                    continue
                # Apply security to each operation
                operation["security"] = [
                    {"oauth2": []},      # Allow OAuth2 password flow
                    {"bearerAuth": []}   # Allow Bearer token
                ]

    # Sort paths alphabetically for better organization in Swagger UI
    if "paths" in openapi_schema:
        sorted_paths = {}
        for path in sorted(openapi_schema["paths"].keys()):
            sorted_paths[path] = openapi_schema["paths"][path]
        openapi_schema["paths"] = sorted_paths

    app.openapi_schema = openapi_schema
    return app.openapi_schema
