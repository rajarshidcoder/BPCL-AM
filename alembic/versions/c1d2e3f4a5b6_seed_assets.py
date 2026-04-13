"""seed assets

Revision ID: c1d2e3f4a5b6
Revises: b3a2c1d4e5f6
Create Date: 2026-02-10 17:10:00.000000

"""

from alembic import op


# revision identifiers, used by Alembic.
revision = 'c1d2e3f4a5b6'
down_revision = 'b3a2c1d4e5f6'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO assets (
            id,
            asset_name,
            asset_description,
            lat,
            long,
            city,
            state,
            pincode,
            status_id,
            created_date,
            updated_date,
            is_active,
            is_deleted,
            created_by,
            updated_by,
            activity_weightage
        ) VALUES
            (
                1,
                'DRS Construction',
                'Construction of District Regulating Station for city gas pressure regulation and distribution',
                '28.4595',
                '77.0266',
                'Gurugram',
                'Haryana',
                '122003',
                9,
                '2025-12-31 06:02:46.368808+00',
                NULL,
                1,
                0,
                NULL,
                NULL,
                '{"equipment": 10, "install_drs": 20, "commissioning": 38, "pneumatic_test": 10, "nitrogen_purging": 22}'::jsonb
            ),
            (
                2,
                'Steel pipeline',
                'This is an assets of steel pipeline',
                '0',
                '0',
                'Kolkata',
                'WB',
                '7000150',
                1,
                '2026-01-05 09:34:22.347968+00',
                NULL,
                1,
                0,
                NULL,
                NULL,
                '{"equipment": 20, "install_drs": 30, "commissioning": 20, "pneumatic_test": 10, "nitrogen_purging": 20}'::jsonb
            )
        ON CONFLICT (id) DO UPDATE SET
            is_active = 1,
            is_deleted = 0
        """
    )

    op.execute(
        """
        UPDATE assets
        SET is_active = 1,
            is_deleted = 0
        WHERE id IN (1, 2)
        """
    )


def downgrade() -> None:
    # op.execute("DELETE FROM assets WHERE id IN (1, 2)")
    pass
