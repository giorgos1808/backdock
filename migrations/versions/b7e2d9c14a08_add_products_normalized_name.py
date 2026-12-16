"""add products.normalized_name and a unique index

Revision ID: b7e2d9c14a08
Revises: a4c1e8b07d55
Create Date: 2026-12-16 18:05:00.000000

normalized_name is match_key(canonical_name): the same folding the catalogue
matcher uses. A unique index on it (empty keys excluded) stops two concurrent
uploads inserting the same product.

Existing rows that fold to the same name are merged first: the oldest row is
kept and order items, labels, and forecasts are repointed at it. If anything
still collides, the migration stops with those names in the error instead of
a raw unique-violation.

Downgrade drops the column and the index. It does not restore rows this
upgrade deleted — a merged catalog cannot be split back apart from here.

"""
import logging

from alembic import op
import sqlalchemy as sa

from app.services.products import merge_duplicate_normalized_names, require_unique_normalized_names
from app.services.text import match_key

# revision identifiers, used by Alembic.
revision = 'b7e2d9c14a08'
down_revision = 'a4c1e8b07d55'
branch_labels = None
depends_on = None

logger = logging.getLogger('alembic.runtime.migration')


def upgrade():
    op.add_column('products', sa.Column('normalized_name', sa.Text(), nullable=True))
    connection = op.get_bind()
    rows = connection.execute(sa.text('SELECT id, canonical_name FROM products')).all()
    for row in rows:
        connection.execute(
            sa.text('UPDATE products SET normalized_name = :normalized WHERE id = :id'),
            {'normalized': match_key(row.canonical_name or ''), 'id': row.id},
        )

    removed = merge_duplicate_normalized_names(connection)
    if removed:
        logger.info('merged %s duplicate product(s) by normalized name', removed)
    require_unique_normalized_names(connection)

    connection.execute(sa.text("UPDATE products SET normalized_name = '' WHERE normalized_name IS NULL"))
    op.alter_column('products', 'normalized_name', nullable=False)
    op.create_index(
        'uq_products_normalized_name',
        'products',
        ['normalized_name'],
        unique=True,
        postgresql_where=sa.text("normalized_name <> ''"),
    )


def downgrade():
    # Merged products stay merged. Dropping the column cannot restore them.
    op.drop_index('uq_products_normalized_name', table_name='products')
    op.drop_column('products', 'normalized_name')
