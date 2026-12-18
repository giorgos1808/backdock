"""add manually_resolved to product_labels

Revision ID: a4c1e8b07d55
Revises: 3e95bc879e70
Create Date: 2026-12-16 18:00:00.000000

A person can reject a label, accept an expired one, or reassign it to an
order line. Reject and accept are visible in match_status; a reassignment
is also "matched", which is what the automatic matcher writes. This flag is
how a later edit tells those apart and leaves the human decision alone.

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a4c1e8b07d55'
down_revision = '3e95bc879e70'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('product_labels', schema=None) as batch_op:
        batch_op.add_column(
            sa.Column('manually_resolved', sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade():
    with op.batch_alter_table('product_labels', schema=None) as batch_op:
        batch_op.drop_column('manually_resolved')
