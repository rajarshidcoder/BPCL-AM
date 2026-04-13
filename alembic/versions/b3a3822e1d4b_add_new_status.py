"""add_new_status

Revision ID: b3a3822e1d4b
Revises: 628d1c6f19e4
Create Date: 2026-03-27 14:44:50.718193

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b3a3822e1d4b'
down_revision = '628d1c6f19e4'
branch_labels = None
depends_on = None

"""seed_full_status_master

Revision ID: b3a3822e1d4b
Revises: b3a2c1d4e5f6
Create Date: 2026-03-27
"""

def upgrade():
    op.execute("""
    INSERT INTO status (
        id,
        status_name,
        status_description,
        is_active,
        is_deleted
    )
    VALUES
    (1,'Yet to assign','Project created but vendor not assigned',1,0),
    (2,'Yet to start','Activity has not started yet',1,0),
    (3,'Saved as draft','Work saved but not submitted',1,0),
    (4,'Submitted','Work submitted',1,0),
    (5,'Submitted to TPI','Submission sent to TPI for review',1,0),
    (6,'Sent for rework','Submission returned for corrections',1,0),
    (7,'Rework submitted','Corrected submission resubmitted',1,0),
    (8,'In progress','Work currently in progress',1,0),
    (9,'Approved','Submission approved',1,0),
    (10,'Completed','Work fully completed',1,0),

    (11,'Supervisor Assignment Pending','Supervisor assignment pending',1,0),
    (12,'Rejected','Submission rejected',1,0),
    (13,'Submitted to EO','Submission sent to Engineer Officer',1,0),
    (14,'Submitted to TM','Submission sent to Territory Manager',1,0),
    (15,'Sent for Rework by EO','EO reviewed and requested corrections',1,0),

    (16,'Document pending','Awaiting pre-construction documents',1,0),
    (17,'Yet to Assign TPI','EO approved but TPI not assigned yet',1,0),

    (18,'Documents Submitted to TPI','Contractor submitted documents for TPI review',1,0),
    (19,'Documents Sent for Rework','TPI returned documents for correction',1,0),

    (20,'Rework Submitted by CON','Contractor submitted corrections',1,0),
    (21,'Rework submitted to EO','Contractor resubmitted to EO',1,0),

    (22,'Documents Rework Submitted','Reworked documents submitted again',1,0),

    (23,'Submitted to DPR','Submitted to DPR for approval',1,0),

    (24,'Drawing Approved','Drawing approved by TPI',1,0),

    (25,'Document Submitted','Documents submitted by contractor',1,0),

    (26,'Pending EO Approval','Submission awaiting EO approval',1,0),

    (27,'Sent for rework by TPI','TPI reviewed submission and sent for corrections',1,0),

    (28,'Rework Submitted to TPI','Contractor resubmitted after corrections',1,0),

    (29,'Drawing submitted to TPI','Drawing submitted for TPI review',1,0),

    (30,'Drawing sent for rework','Drawing reviewed by TPI and returned for correction',1,0),

    (31,'Drawing rework submitted','Corrected drawing resubmitted to TPI',1,0),

    (32,'Pending PESO doc upload','Awaiting PESO document upload',1,0),

    (33,'Resubmission required','Submission requires resubmission',1,0),

    (34,'Captured','Data captured but not yet submitted',1,0),

    (35,'Rework Submitted by TPI','TPI resubmitted after corrections',1,0)

    ON CONFLICT (id)
    DO UPDATE SET
        status_name = EXCLUDED.status_name,
        status_description = EXCLUDED.status_description,
        is_active = EXCLUDED.is_active;
    """)

def downgrade():

    op.execute("""
    DELETE FROM status
    WHERE id BETWEEN 29 AND 35
    """)