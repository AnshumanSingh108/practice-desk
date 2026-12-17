"""chat sessions/messages and scoped answer cache

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None
J = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    op.create_table('chat_sessions',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('firm_id', sa.String(36), nullable=False),
        sa.Column('client_id', sa.String(36), sa.ForeignKey('clients.id'), nullable=False),
        sa.Column('user_id', sa.String(36), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('title', sa.String(200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    for c in ('firm_id', 'client_id', 'user_id'):
        op.create_index(f'ix_chat_sessions_{c}', 'chat_sessions', [c])
    op.create_table('chat_messages',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('session_id', sa.String(36), sa.ForeignKey('chat_sessions.id'), nullable=False),
        sa.Column('role', sa.String(10), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('result', J, nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_chat_messages_session_id', 'chat_messages', ['session_id'])
    op.create_table('answer_cache',
        sa.Column('key', sa.String(64), primary_key=True),
        sa.Column('firm_id', sa.String(36), nullable=False),
        sa.Column('client_id', sa.String(36), nullable=False),
        sa.Column('index_version', sa.Integer(), nullable=False),
        sa.Column('question', sa.Text(), nullable=False),
        sa.Column('response', J, nullable=False),
        sa.Column('hits', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False))
    op.create_index('ix_answer_cache_client_id', 'answer_cache', ['client_id'])


def downgrade() -> None:
    op.drop_table('answer_cache')
    op.drop_table('chat_messages')
    op.drop_table('chat_sessions')
