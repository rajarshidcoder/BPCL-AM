"""add_refresh_token_and_security_tables

Revision ID: 501cefd0dc3c
Revises: 480386e88748
Create Date: 2026-02-07 19:03:08.456740

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


# revision identifiers, used by Alembic.
revision = '501cefd0dc3c'
down_revision = '480386e88748'
branch_labels = None
depends_on = None


def upgrade() -> None:
    existing_tables = inspect(op.get_bind()).get_table_names()

    # Create refresh_tokens table
    if 'refresh_tokens' not in existing_tables:
        op.create_table(
            'refresh_tokens',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('token', sa.String(length=500), nullable=False),
            sa.Column('user_id', sa.Integer(), nullable=False),
            sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
            sa.Column('revoked', sa.Boolean(), nullable=False, server_default=sa.text('false')),
            sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
            sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('id')
        )
        op.create_index(op.f('ix_refresh_tokens_token'), 'refresh_tokens', ['token'], unique=True)

    # Create token_blacklist table
    if 'token_blacklist' not in existing_tables:
        op.create_table(
            'token_blacklist',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('jti', sa.String(length=36), nullable=False),
            sa.Column('blacklisted_on', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
            sa.PrimaryKeyConstraint('id')
        )
        op.create_index(op.f('ix_token_blacklist_jti'), 'token_blacklist', ['jti'], unique=True)

    # Create used_otps table
    if 'used_otps' not in existing_tables:
        op.create_table(
            'used_otps',
            sa.Column('id', sa.Integer(), nullable=False),
            sa.Column('username', sa.String(), nullable=False),
            sa.Column('otp_hash', sa.String(), nullable=False),
            sa.Column('used_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=True),
            sa.PrimaryKeyConstraint('id')
        )
        op.create_index(op.f('ix_used_otps_otp_hash'), 'used_otps', ['otp_hash'], unique=False)
        op.create_index(op.f('ix_used_otps_username'), 'used_otps', ['username'], unique=False)


def downgrade() -> None:
    # Drop tables in reverse order
    op.drop_index(op.f('ix_used_otps_username'), table_name='used_otps')
    op.drop_index(op.f('ix_used_otps_otp_hash'), table_name='used_otps')
    op.drop_table('used_otps')
    
    op.drop_index(op.f('ix_token_blacklist_jti'), table_name='token_blacklist')
    op.drop_table('token_blacklist')
    
    op.drop_index(op.f('ix_refresh_tokens_token'), table_name='refresh_tokens')
    op.drop_table('refresh_tokens')