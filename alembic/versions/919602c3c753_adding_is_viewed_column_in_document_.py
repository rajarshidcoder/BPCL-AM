"""adding is_viewed column in Document table

Revision ID: 919602c3c753
Revises: 9c450d861946
Create Date: 2026-02-27 10:19:02.422736

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '919602c3c753'
down_revision = '9c450d861946'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE documents ADD COLUMN IF NOT EXISTS is_viewed BOOLEAN NOT NULL DEFAULT false")

def downgrade() -> None:
    op.execute("ALTER TABLE documents DROP COLUMN IF EXISTS is_viewed")