"""chunks (text + pgvector embedding) and per-client index_version

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    pg = op.get_bind().dialect.name == "postgresql"
    if pg:
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    json_t = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')
    op.create_table('chunks',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('document_id', sa.String(length=36), nullable=False),
        sa.Column('firm_id', sa.String(length=36), nullable=False),
        sa.Column('client_id', sa.String(length=36), nullable=False),
        sa.Column('ordinal', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('section_path', sa.Text(), nullable=False),
        sa.Column('clause_ref', sa.String(length=20), nullable=True),
        sa.Column('page_start', sa.Integer(), nullable=False),
        sa.Column('page_end', sa.Integer(), nullable=False),
        sa.Column('bbox', json_t, nullable=True),
        sa.Column('text', sa.Text(), nullable=False),
        sa.Column('embedding', sa.JSON().with_variant(Vector(384), 'postgresql'), nullable=True),
        sa.Column('embed_model', sa.String(length=40), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
        sa.PrimaryKeyConstraint('id'))
    op.create_index('ix_chunks_document_id', 'chunks', ['document_id'])
    op.create_index('ix_chunks_firm_id', 'chunks', ['firm_id'])
    op.create_index('ix_chunks_client_id', 'chunks', ['client_id'])
    op.add_column('clients', sa.Column('index_version', sa.Integer(), server_default='0', nullable=False))
    if pg:
        # keyword search (Step 5 hybrid retrieval) + approximate nearest-neighbour search
        op.execute("ALTER TABLE chunks ADD COLUMN tsv tsvector GENERATED ALWAYS AS "
                   "(to_tsvector('english', coalesce(section_path,'') || ' ' || text)) STORED")
        op.execute("CREATE INDEX ix_chunks_tsv ON chunks USING gin (tsv)")
        op.execute("CREATE INDEX ix_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops)")


def downgrade() -> None:
    op.drop_column('clients', 'index_version')
    op.drop_table('chunks')
