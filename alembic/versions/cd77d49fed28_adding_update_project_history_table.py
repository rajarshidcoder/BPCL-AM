"""add project edit history table

Revision ID: cd77d49fed28
Revises: bd0f05771d5a
Create Date: 2026-03-16 14:20:57.336198
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "cd77d49fed28"
down_revision = "bd0f05771d5a"
branch_labels = None
depends_on = None


def _index_exists(inspector, table_name: str, index_name: str) -> bool:
    return any(idx.get("name") == index_name for idx in inspector.get_indexes(table_name))


def _column_exists(inspector, table_name: str, column_name: str) -> bool:
    return any(column.get("name") == column_name for column in inspector.get_columns(table_name))


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("project_edit_history"):
        op.create_table(
            "project_edit_history",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("project_id", sa.Integer(), sa.ForeignKey("projects.id"), nullable=False),
            sa.Column("history_type", sa.String(length=50), server_default="project", nullable=False),
            sa.Column("field_name", sa.String(length=100), nullable=False),
            sa.Column("previous_value", sa.Text(), nullable=True),
            sa.Column("updated_value", sa.Text(), nullable=True),
            sa.Column("previous_document_path", sa.String(length=512), nullable=True),
            sa.Column("updated_document_path", sa.String(length=512), nullable=True),
            sa.Column("updated_by_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("created_date", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        )

    inspector = sa.inspect(bind)
    if inspector.has_table("project_edit_history") and not _column_exists(inspector, "project_edit_history", "history_type"):
        op.add_column(
            "project_edit_history",
            sa.Column("history_type", sa.String(length=50), server_default="project", nullable=False),
        )
    if inspector.has_table("project_edit_history") and not _column_exists(inspector, "project_edit_history", "previous_document_path"):
        op.add_column(
            "project_edit_history",
            sa.Column("previous_document_path", sa.String(length=512), nullable=True),
        )
    if inspector.has_table("project_edit_history") and not _column_exists(inspector, "project_edit_history", "updated_document_path"):
        op.add_column(
            "project_edit_history",
            sa.Column("updated_document_path", sa.String(length=512), nullable=True),
        )

    inspector = sa.inspect(bind)
    if inspector.has_table("project_edit_history") and not _index_exists(
        inspector, "project_edit_history", "ix_project_edit_history_project_id"
    ):
        op.create_index("ix_project_edit_history_project_id", "project_edit_history", ["project_id"], unique=False)

    if inspector.has_table("project_edit_history") and not _index_exists(
        inspector, "project_edit_history", "ix_project_edit_history_created_date"
    ):
        op.create_index("ix_project_edit_history_created_date", "project_edit_history", ["created_date"], unique=False)

    if inspector.has_table("project_edit_history") and not _index_exists(
        inspector, "project_edit_history", "ix_project_edit_history_history_type"
    ):
        op.create_index("ix_project_edit_history_history_type", "project_edit_history", ["history_type"], unique=False)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if inspector.has_table("project_edit_history"):
        if _index_exists(inspector, "project_edit_history", "ix_project_edit_history_history_type"):
            op.drop_index("ix_project_edit_history_history_type", table_name="project_edit_history")
        if _index_exists(inspector, "project_edit_history", "ix_project_edit_history_project_id"):
            op.drop_index("ix_project_edit_history_project_id", table_name="project_edit_history")
        if _index_exists(inspector, "project_edit_history", "ix_project_edit_history_created_date"):
            op.drop_index("ix_project_edit_history_created_date", table_name="project_edit_history")
        op.drop_table("project_edit_history")
