"""seed status

Revision ID: b3a2c1d4e5f6
Revises: a18071a06c6e
Create Date: 2026-02-10 12:30:00.000000

"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b3a2c1d4e5f6'
down_revision = 'a18071a06c6e'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        WITH data (
            id,
            status_name,
            status_description,
            created_date,
            updated_date,
            is_active,
            is_deleted,
            created_by,
            updated_by
        ) AS (
            VALUES
                (1, 'Yet to assign', 'Project/Site created, but primary vendors (Contractor/TPI) have not been assigned yet.', '2025-12-25 01:04:55.374077+00'::timestamptz, NULL::timestamptz, 1, 0, NULL::integer, NULL::integer),
                (2, 'Yet to start', 'Activity has not started yet.', '2025-12-25 01:12:03.933102+00', NULL, 1, 0, NULL, NULL),
                (3, 'Saved as draft', 'Work has been saved but not submitted.', '2025-12-25 01:12:24.914158+00', NULL, 1, 0, NULL, NULL),
                (4, 'Submitted', 'Work has been submitted.', '2025-12-25 01:14:00.294974+00', NULL, 1, 0, NULL, NULL),
                (5, 'Submitted to TPI', 'Submission sent to TPI for review.', '2025-12-25 01:14:57.986737+00', NULL, 1, 0, NULL, NULL),
                (6, 'Sent for rework', 'Submission sent back for corrections.', '2025-12-25 01:15:16.239778+00', NULL, 1, 0, NULL, NULL),
                (7, 'Rework submitted', 'Reworked submission has been sent again.', '2025-12-25 01:15:29.257316+00', NULL, 1, 0, NULL, NULL),
                (8, 'In progress', 'Work is currently in progress.', '2025-12-25 01:15:44.646598+00', NULL, 1, 0, NULL, NULL),
                (9, 'Approved', 'Submission has been approved.', '2025-12-25 01:16:04.055632+00', NULL, 1, 0, NULL, NULL),
                (10, 'Completed', 'Work has been fully completed.', '2025-12-25 01:16:14.223318+00', NULL, 1, 0, NULL, NULL),
                (11, 'Supervisor Assignment Pending', 'Assignment is pending.', '2025-12-25 01:19:32.194252+00', NULL, 1, 0, NULL, NULL),
                (12, 'Rejected', 'Submission has been rejected.', '2026-01-06 16:26:55.523272+00', NULL, 1, 0, NULL, NULL),
                (13, 'Submitted to EO', 'Submission sent to EO.', '2026-01-09 07:12:32.710143+00', NULL, 1, 0, NULL, NULL),
                (14, 'Submitted to TM', 'Submission sent to TM.', '2026-01-16 07:33:53.257824+00', NULL, 1, 0, NULL, NULL),
                (15, 'Sent for Rework by EO', 'The BPCL Engineer (EO) has reviewed the site and sent it back to the Contractor for corrections.', '2026-01-21 15:52:30.232325+00', NULL, 1, 0, NULL, NULL),
                (16, 'Document pending', 'The site is approved and a TPI is assigned. Awaiting pre-construction document uploads from the Contractor.', '2026-01-21 15:52:49.704383+00', NULL, 1, 0, NULL, NULL),
                (17, 'Yet to Assign TPI', 'The BPCL Engineer (EO) has approved the site, but a TPI has not yet been assigned.', '2026-01-21 15:53:01.718968+00', NULL, 1, 0, NULL, NULL),
                (18, 'Documents Submitted to TPI', 'The Contractor has submitted the pre-construction documents for TPI review.', '2026-01-21 15:53:13.784143+00', NULL, 1, 0, NULL, NULL),
                (19, 'Documents Sent for Rework', 'The TPI has reviewed the documents and sent them back to the Contractor for corrections.', '2026-01-21 15:53:19.815224+00', NULL, 1, 0, NULL, NULL),
                (20, 'Rework Submitted by CON', 'Contractor has submitted the rework', '2026-01-21 15:58:40.438698+00', NULL, 1, 0, NULL, NULL),
                (21, 'Rework submitted to EO', 'Contractor submit to engineer officer', '2026-01-23 06:12:48.976195+00', NULL, 1, 0, NULL, NULL),
                (22, 'Documents Rework Submitted', 'Documents rework submitted by contractor for TPI review', '2026-01-25 11:51:41.413818+00', NULL, 1, 0, NULL, NULL),
                (23, 'Submitted in DPR', 'Submitted to DPR by contractor for approval', '2026-01-26 15:37:48.231039+00', NULL, 1, 0, NULL, NULL),
                (24, 'Document Approved', 'Documents approved by TPI', '2026-01-26 15:47:45.916696+00', NULL, 1, 0, NULL, NULL),
                (25, 'Document Submitted', 'Documents submitted by contractor', '2026-01-26 15:48:14.790734+00', NULL, 1, 0, NULL, NULL),
                (26, 'Pending EO Approval', 'The submission is awaiting review and approval from the EO.', '2026-01-26 15:49:14.790734+00', NULL, 1, 0, NULL, NULL),
                (27, 'Sent for rework by TPI', 'The TPI has reviewed the submission and returned it for corrections or clarifications.', '2026-01-26 15:50:14.790734+00', NULL, 1, 0, NULL, NULL),
                (28, 'Rework Submitted to TPI', 'The revised submission has been resubmitted to TPI after addressing the previously raised observations.', '2026-01-26 15:51:14.790734+00', NULL, 1, 0, NULL, NULL)
        ),
        updated AS (
            UPDATE status s
            SET
                status_name = d.status_name,
                status_description = d.status_description,
                created_date = d.created_date,
                updated_date = d.updated_date,
                is_active = d.is_active,
                is_deleted = d.is_deleted,
                created_by = d.created_by,
                updated_by = d.updated_by
            FROM data d
            WHERE s.id = d.id OR s.status_name = d.status_name
            RETURNING s.id
        )
        INSERT INTO status (
            id,
            status_name,
            status_description,
            created_date,
            updated_date,
            is_active,
            is_deleted,
            created_by,
            updated_by
        )
        SELECT
            d.id,
            d.status_name,
            d.status_description,
            d.created_date,
            d.updated_date,
            d.is_active,
            d.is_deleted,
            d.created_by,
            d.updated_by
        FROM data d
        WHERE NOT EXISTS (
            SELECT 1 FROM status s WHERE s.id = d.id OR s.status_name = d.status_name
        );
        """
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM status WHERE id IN (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28)"
    )
 
