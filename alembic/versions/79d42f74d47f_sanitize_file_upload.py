"""sanitize_file_upload

Revision ID: 79d42f74d47f
Revises: bd0f05771d5a
Create Date: 2026-01-30 13:16:08.748264

"""
import json

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '79d42f74d47f'
down_revision = 'f704662bd5d2'
branch_labels = None
depends_on = None


def sanitize_table(connection, table_name, columns):
    """Helper function to sanitize JSON columns in a table.

    This function takes a database connection, a table name, and a list of columns as input.
    It executes a SQL query to retrieve the specified columns from the table.
    For each row, it checks the value of each column and performs the following operations:
    - If the value is None, it sets the value in the updates dictionary to an empty list.
    - If the value is an empty dictionary, it also sets the value to an empty list.
    - If the value is a string and does not contain a '/', it sets the value to an empty list.
    - If the value is a list, it filters the list to keep only items that are strings and contain a '/'.

    If the updates dictionary is not empty, the function constructs an SQL update statement to update the
    specified columns in the table with the values from the updates dictionary.
    The id column is used as the condition to update the specific row.
    """
    col_list = ', '.join(['id'] + columns)
    query = f"SELECT {col_list} FROM {table_name}"
    result = connection.execute(sa.text(query))

    for row in result:
        row_id = row[0]
        updates = {}

        for i, col in enumerate(columns, 1):
            value = row[i]
            if value is None:
                # Set null values to empty list
                updates[col] = json.dumps([])
            elif isinstance(value, dict) and not value:
                # Empty dict/object {} -> empty list []
                updates[col] = json.dumps([])
            elif isinstance(value, str):
                # Convert string to list, but only keep items with paths (containing '/')
                # This filters out standalone filenames
                if '/' in value:
                    updates[col] = json.dumps([value])
                else:
                    # Standalone filename without path, set to empty list
                    updates[col] = json.dumps([])
            elif isinstance(value, list):
                # Filter the list to keep only items with paths
                filtered = [item for item in value if isinstance(item, str) and '/' in item]
                updates[col] = json.dumps(filtered)

        if updates:
            set_clause = ', '.join([f'{k} = :{k}' for k in updates.keys()])
            update_stmt = sa.text(
                f"UPDATE {table_name} SET {set_clause} WHERE id = :id"
            )
            connection.execute(update_stmt, {**updates, 'id': row_id})


def upgrade() -> None:
    # Get connection from the context
    connection = op.get_bind()

    # Define tables and their columns to sanitize
    tables_to_sanitize = {
        'install_drs_activities': ['image_keys', 'report_keys'],
        'nitrogen_purging_activities': ['image_keys', 'report_keys'],
        'commissioning_activities': ['image_keys', 'meter_image_keys', 'report_keys'],
        'pneumatic_test_activities': ['media_keys'],
        'toolbox_talks': ['media_keys'],
        'sub_equipments': ['media_keys'],
        'projects': ['project_document_paths'],
    }

    # Sanitize each table
    for table_name, columns in tables_to_sanitize.items():
        try:
            sanitize_table(connection, table_name, columns)
        except Exception as e:
            # Skip tables that don't exist
            pass

    # connection.commit()


def downgrade() -> None:
    pass
