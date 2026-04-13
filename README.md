
# FastAPI HMVC Async Scaffold

Features:
- FastAPI HMVC structure (modules)
- Async SQLAlchemy 2.0 with asyncpg
- Alembic migrations (uses sync engine for migrations)
- JWT authentication (PyJWT / python-jose)
- Docker + docker-compose with Postgres & pgAdmin
- Alembic auto-migration step in container startup (alembic upgrade head)

## Run locally with Python (recommended inside venv):
```bash
pip install -r requirements.txt
# set DATABASE_URL in .env or env var
uvicorn app.main:app --reload
```

## Docker Setup

### Prerequisites
- Docker & Docker Compose installed

### Local Development
```bash
docker-compose up --build
```
- **API**: http://localhost:8000
- **pgAdmin**: http://localhost:5051 (admin@bpcl.com / admin)
- **PostgreSQL**: localhost:5432 (postgres / postgres)

> **Note**: In local development mode, the backend will wait for a debugger to attach before starting. See the [Debugging](#debugging-with-vs-code) section below.

### Debugging with VS Code
1. Start the containers: `docker-compose up --build -d`.
2. The backend will show `Waiting for debugger to attach...` in the logs.
3. Open the **Run and Debug** view in VS Code (`Ctrl+Shift+D`).
4. Select **"Docker: Attach Backend"** and press **F5**.
5. Set breakpoints in your code and they will be hit during execution.

### UAT (User Acceptance Testing)
```bash
docker-compose -f docker-compose.yml -f docker-compose.uat.yml up --build
```
- **API**: http://localhost:8001
- **pgAdmin**: http://localhost:5051 (admin@uat.com / uatadmin)
- **PostgreSQL**: localhost:5433 (uat_user / uat_password)

### Production
```bash
# IMPORTANT: Edit docker-compose.prod.yml and change default credentials before deploying!
docker-compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```
- **API**: http://localhost:8000
- **pgAdmin**: http://127.0.0.1:5052 (localhost only for security)
- **PostgreSQL**: Internal network only (not exposed)

### pgAdmin Connection Setup
1. Open pgAdmin in browser
2. Add New Server:
   - **Name**: asset-management-db
   - **Host**: db (container name)
   - **Port**: 5432
   - **Username/Password**: See credentials in respective docker-compose file

### Useful Commands
```bash
# Stop all containers
docker-compose down

# Stop and remove volumes (WARNING: deletes database data)
docker-compose down -v

# View logs
docker-compose logs -f web

# Run migrations manually
docker-compose exec web alembic upgrade head
```

