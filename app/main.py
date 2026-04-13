
import logging
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.api.v1.api import api_router
from app.core.config import settings
from app.core.swagger import custom_openapi, FASTAPI_CONFIG
import asyncio
from app.core.messaging.consumer import run_sync_worker
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from app.core.rate_limit import limiter
from app.core.redis import init_redis, close_redis

# Configure root logging so module-level loggers emit to the console
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logging.getLogger().setLevel(logging.DEBUG)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("hpack").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)
# Configure SEQ logging if enabled
if settings.ENABLE_SEQ_LOGGING:
    try:
        import seqlog
        seqlog.log_to_seq(
            server_url=settings.SEQ_SERVER_URL,
            api_key=settings.SEQ_API_KEY,
            level=logging.INFO,
            batch_size=10,
            auto_flush_timeout=2,
            override_root_logger=True,  # Required to capture logs from root logger
        )
        logging.info(f"SEQ logging enabled. Server URL: {settings.SEQ_SERVER_URL}")
    except ImportError:
        logging.warning("SEQ logging is enabled but seqlog package is not installed. Install it with: pip install seqlog")
    except Exception as e:
        logging.warning(f"Failed to initialize SEQ logging: {e}")
else:
    logging.info("SEQ logging is disabled")

# Initialize FastAPI app with Swagger configuration
app = FastAPI(**FASTAPI_CONFIG)


# Configure custom OpenAPI schema from swagger.py
app.openapi = lambda: custom_openapi(app)

# CORS Middleware - must be added before routes
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type", "Accept", "Origin", "X-Requested-With"],
    expose_headers=["Content-Length", "X-Request-Id"],
    max_age=600,  # Cache preflight requests for 10 minutes
)

@app.middleware("http")
async def add_security_headers(request, call_next):
    """
    Middleware to add security headers to every response.
    Prevents XSS, Clickjacking, MIME sniffing, and enforces HTTPS.
    """
    response = await call_next(request)
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers[
        "Content-Security-Policy"] = "default-src 'self'; script-src 'self' 'unsafe-inline' cdn.jsdelivr.net; style-src 'self' 'unsafe-inline' cdn.jsdelivr.net; img-src 'self' data: cdn.jsdelivr.net;"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    
    # Remove Server header to prevent banner grabbing
    if "Server" in response.headers:
        del response.headers["Server"]
        
    return response

# Rate Limiting
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)
@app.on_event("startup")
async def startup_event():
    """
    Starts the Azure Service Bus Consumer when the API starts.
    """
    # create_task starts it in the background without waiting for it to finish
    asyncio.create_task(run_sync_worker())
    await init_redis()
    settings.encrypt_credentials()

    logger.info(" Application started successfully")
    print("LOG: Background Sync Worker Initialized.")
@app.on_event("shutdown")
async def shutdown_event():
    """
    Cleanly shutdown resources when the application stops.
    """
    await close_redis()
    logging.info("Application shutdown completed")
app.include_router(api_router)
# This line was commented out in the original instruction, but not in the provided code.
# The instruction asks to remove a commented out block *after* app.include_router.
# Given the provided code, there is no commented out block after an app.include_router.
# However, the example diff implies removing the FastAPI app definition and CORS middleware.
# I will assume the instruction meant to remove the FastAPI app definition and CORS middleware,
# as it is the only block that fits the "remove" pattern in the example diff.
# If the instruction was literal about "commented out code block starting after app.include_router",
# and app.include_router was not present, then no change would be made.
# But the example diff clearly shows a removal.

@app.get("/", tags=["Health"])
async def root():
    """Health check endpoint."""
    return {"status": "healthy", "message": "API is running"}


@app.get("/health", tags=["Health"])
async def health_check():
    """Detailed health check endpoint."""
    return {"status": "healthy"}


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=True)
 