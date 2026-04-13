"""seed_steel_pipeline_master_activities

Revision ID: bd0f05771d5a
Revises: 7f7ecd6c4f01
Create Date: 2026-01-29 22:43:06.096411

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'bd0f05771d5a'
down_revision = '7f7ecd6c4f01'
branch_labels = None
depends_on = None
STEEL_PIPELINE_ACTIVITIES = [
    # --- Construction ---
    'Trenching',
    'Stringing',
    'Welding',
    'NDT/RT inspection',
    'Coating',
    'Lowering',
    'Backfilling',
    'Pulling',

    # --- Equipment ---
    'Create Equipment',

    # --- Testing ---
    'As-Built Diagram & Pipe Book',
    'Flushing',
    'Hydro testing',
    'Swabbing',
    'Nitrogen Purging',

    # --- Commissioning ---
    'Commissioning',
    'Pipe Book Upload'
]
ASSET_ID_FOR_STEEL = 2  # Assuming '2' is the ID for 'Steel Pipeline' in your 'assets' table


def upgrade() -> None:
    # Use a temporary connection to query data
    bind = op.get_bind()
    session = sa.orm.Session(bind=bind)

    # Get metadata for the tables we need
    master_activities_table = sa.Table('master_activities', sa.MetaData(), autoload_with=bind)

    # 1. Check which activities already exist in the database
    existing_activities_query = sa.select(master_activities_table.c.name).where(
        master_activities_table.c.asset_id == ASSET_ID_FOR_STEEL
    )
    existing_names = {row[0] for row in session.execute(existing_activities_query)}

    # 2. Prepare only the NEW activities for insertion
    new_activities_to_insert = [
        {'asset_id': ASSET_ID_FOR_STEEL, 'name': name}
        for name in STEEL_PIPELINE_ACTIVITIES
        if name not in existing_names
    ]

    # 3. Bulk insert if there are any new activities
    if new_activities_to_insert:
        op.bulk_insert(master_activities_table, new_activities_to_insert)
        print(f"INFO: Seeded {len(new_activities_to_insert)} new Steel Pipeline master activities.")
    else:
        print("INFO: All Steel Pipeline master activities already exist. No action taken.")


def downgrade() -> None:
    # This will delete ALL Steel Pipeline activities, which is standard for a seed rollback
    op.execute(
        f"DELETE FROM master_activities WHERE asset_id = {ASSET_ID_FOR_STEEL}"
    )