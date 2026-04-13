"""Backfill project_edit_history columns if missing.

Revision ID: f0a9c1b2d3e4
Revises: cd77d49fed28
Create Date: 2026-03-16 17:05:00.000000
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "f0a9c1b2d3e4"
down_revision = "cd77d49fed28"
branch_labels = None
depends_on = None


def _column_exists(inspector, table_name: str, column_name: str) -> bool:
    return any(column.get("name") == column_name for column in inspector.get_columns(table_name))


def _index_exists(inspector, table_name: str, index_name: str) -> bool:
    return any(index.get("name") == index_name for index in inspector.get_indexes(table_name))


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("project_edit_history"):
        return

    if not _column_exists(inspector, "project_edit_history", "history_type"):
        op.add_column(
            "project_edit_history",
            sa.Column("history_type", sa.String(length=50), server_default="project", nullable=False),
        )

    if not _column_exists(inspector, "project_edit_history", "previous_document_path"):
        op.add_column(
            "project_edit_history",
            sa.Column("previous_document_path", sa.String(length=512), nullable=True),
        )

    if not _column_exists(inspector, "project_edit_history", "updated_document_path"):
        op.add_column(
            "project_edit_history",
            sa.Column("updated_document_path", sa.String(length=512), nullable=True),
        )

    inspector = sa.inspect(bind)
    if not _index_exists(inspector, "project_edit_history", "ix_project_edit_history_history_type"):
        op.create_index("ix_project_edit_history_history_type", "project_edit_history", ["history_type"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("project_edit_history"):
        return

    if _index_exists(inspector, "project_edit_history", "ix_project_edit_history_history_type"):
        op.drop_index("ix_project_edit_history_history_type", table_name="project_edit_history")

    inspector = sa.inspect(bind)
    if _column_exists(inspector, "project_edit_history", "updated_document_path"):
        op.drop_column("project_edit_history", "updated_document_path")

    if _column_exists(inspector, "project_edit_history", "previous_document_path"):
        op.drop_column("project_edit_history", "previous_document_path")

    if _column_exists(inspector, "project_edit_history", "history_type"):
        op.drop_column("project_edit_history", "history_type")
