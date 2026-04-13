<!-- Project-specific Copilot instructions for AI coding agents -->
# Asset Management Backend — Copilot Instructions

Quick context
- This is a FastAPI-based async backend (app/) using SQLAlchemy 2.0 async engine and Pydantic v2 settings.
- Primary surface: REST routers under `app/api/v1/api.py` that mount module routers from `app/modules/*`.

Architecture highlights (what matters)
- Entrypoint: `app/main.py` — registers CORS, mounts `api_router`, and runs with Uvicorn.
- Routing: `app/api/v1/api.py` composes feature routers via `include_router(...)` with path prefixes like `/assets`, `/projects`, `/sites`.
- Modules: each feature lives in `app/modules/<feature>` with `router.py` (or `routes.py`), `service.py`, `models.py`, `schemas.py`.
- Service layer: `app/modules/*/service.py` typically extends `app/modules/common/base_service.py` for DB-centric operations.
- DB: `app/core/database.py` exposes `get_db()` dependency that yields an async SQLAlchemy `AsyncSession`. Models inherit from `Base`.
- Config: `app/core/config.py` uses `pydantic-settings` and reads `.env` (see `Settings` and `CORS_ORIGINS` parsing).

Key coding patterns to follow
- Async-first: use `async def` for request handlers and service methods; DB operations expect `AsyncSession` and `await`-ed queries.
- Dependency injection: route handlers accept `db: AsyncSession = Depends(get_db)` and `current_user = Depends(get_current_active_user)` where required.
- Service composition: call `service = <feature>_service` (module-level singleton) and use `service.get()`, `create()`, `update()`, `delete()`.
- Pydantic schemas: input/response models are in `app/modules/*/schemas.py` and are used in route `response_model` and request bodies.
- Eager loading: services override `_apply_eager_loading()` to add `selectinload(...)` for relations.
- Error handling: routers often catch `IntegrityError`, call `await db.rollback()` and raise `HTTPException` with appropriate status.

Developer workflows (commands)
- Run locally with hot-reload: `uvicorn app.main:app --reload --host 0.0.0.0 --port 8000` (or `python -m app.main`).
- Run tests: `pytest -q` — tests use `tests/conftest.py` which sets an in-memory SQLite DB and provides fixtures.
- Migrations: use Alembic (alembic.ini present). Typical commands: `alembic revision --autogenerate -m "msg"` and `alembic upgrade head`.
- Docker: repo includes `Dockerfile` and `docker-compose*.yml` for local/uat/prod scenarios.

Integration and external dependencies
- Database: async DB driver configured by `DATABASE_URL` (env); production often uses Postgres (`asyncpg`) while tests use `sqlite+aiosqlite`.
- Azure Blob: `AZURE_STORAGE_CONNECTION_STRING` expected by some modules (see `app/core/config.py` and modules that upload blobs).
- Auth: JWT via `python-jose` and auth helpers in `app/modules/auth` (look for token creation and `get_current_active_user`).

Tests and mocking specifics
- `tests/conftest.py` overrides `get_db` to inject a mock session or an in-memory engine; prefer using provided fixtures rather than changing global state.
- Use `AsyncClient` with `ASGITransport(app=app)` to test routes without network.

What to avoid / watch-outs
- Synchronous DB calls: do not use blocking DB APIs; use `AsyncSession` patterns used in `app/modules/*` services.
- Changing `get_db()` signature or session lifecycle may break tests that patch the dependency.
- `expire_on_commit=False` is used in sessionmaker — do not revert unless you handle detached instances.

Files to inspect for examples
- `app/main.py` (entry & CORS)
- `app/api/v1/api.py` (router composition)
- `app/core/database.py` (engine/session/get_db)
- `app/core/config.py` (settings parsing)
- `app/modules/assets/service.py` (service pattern & eager loading)
- `tests/conftest.py` (test DB and fixtures)

If you need clarification
- Ask which feature or module to modify and whether you should run tests or update migrations. Provide line-anchored references when requesting permission to change DB models or global dependencies.

-- End of instructions