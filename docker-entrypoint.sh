#!/bin/sh
set -e

echo "Waiting for PostgreSQL to be ready..."

# Extract database connection details from DATABASE_URL
# Format: postgresql+asyncpg://user:password@host:port/database
# DB_HOST=$(echo $DATABASE_URL | sed -n 's/.*@\(.*\):[0-9]*.*/\1/p')
# DB_PORT=$(echo $DATABASE_URL | sed -n 's/.*:\([0-9]*\)\/.*/\1/p')
# DB_NAME=$(echo $DATABASE_URL | sed -n 's/.*\/\(.*\)/\1/p')

# Wait for PostgreSQL to be ready
until PGPASSWORD=$POSTGRES_PASSWORD psql -h "$DB_HOST" -p "${DB_PORT:-5432}" -U "$DB_USER" -d "$DB_NAME" -c '\q' 2>/dev/null; do
  echo "PostgreSQL is unavailable - sleeping"
  sleep 2
done

echo "PostgreSQL is up and running!"

echo "Running alembic migrations..."
alembic upgrade head

echo "Starting uvicorn..."
# Check if --reload flag is passed
if [ "$1" = "--reload" ]; then
  uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
else
  uvicorn app.main:app --host 0.0.0.0 --port 8000
fi
