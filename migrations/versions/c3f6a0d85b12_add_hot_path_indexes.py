"""indexes for hot foreign keys and list filters

Revision ID: c3f6a0d85b12
Revises: b7e2d9c14a08
Create Date: 2026-12-16 18:10:00.000000

order_items and product_labels are loaded through their order and product
foreign keys. The dock, receiving, and forecast screens also filter or sort
on product_labels.match_status, product_labels.created_at,
supplier_orders.created_at, supplier_orders.supplier_name,
product_forecasts.predicted_at, and scans.created_at. Postgres does not
index foreign keys by itself.

The (product_id, predicted_at) index serves "latest forecast for this
product". predicted_at on its own serves the forecast tab's "most recent
forecast of any product" lookup, which that composite cannot.

Names match the Index() declarations on the models.

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'c3f6a0d85b12'
down_revision = 'b7e2d9c14a08'
branch_labels = None
depends_on = None


def upgrade():
    op.create_index('ix_order_items_order_id', 'order_items', ['order_id'])
    op.create_index('ix_order_items_product_id', 'order_items', ['product_id'])
    op.create_index('ix_product_labels_order_id', 'product_labels', ['order_id'])
    op.create_index('ix_product_labels_product_id', 'product_labels', ['product_id'])
    op.create_index('ix_product_labels_match_status', 'product_labels', ['match_status'])
    op.create_index('ix_product_labels_created_at', 'product_labels', ['created_at'])
    op.create_index(
        'ix_product_forecasts_product_id_predicted_at',
        'product_forecasts',
        ['product_id', 'predicted_at'],
    )
    op.create_index('ix_product_forecasts_predicted_at', 'product_forecasts', ['predicted_at'])
    op.create_index('ix_supplier_orders_created_at', 'supplier_orders', ['created_at'])
    op.create_index('ix_supplier_orders_supplier_name', 'supplier_orders', ['supplier_name'])
    op.create_index('ix_scans_created_at', 'scans', ['created_at'])


def downgrade():
    op.drop_index('ix_scans_created_at', table_name='scans')
    op.drop_index('ix_supplier_orders_supplier_name', table_name='supplier_orders')
    op.drop_index('ix_supplier_orders_created_at', table_name='supplier_orders')
    op.drop_index('ix_product_forecasts_predicted_at', table_name='product_forecasts')
    op.drop_index('ix_product_forecasts_product_id_predicted_at', table_name='product_forecasts')
    op.drop_index('ix_product_labels_created_at', table_name='product_labels')
    op.drop_index('ix_product_labels_match_status', table_name='product_labels')
    op.drop_index('ix_product_labels_product_id', table_name='product_labels')
    op.drop_index('ix_product_labels_order_id', table_name='product_labels')
    op.drop_index('ix_order_items_product_id', table_name='order_items')
    op.drop_index('ix_order_items_order_id', table_name='order_items')
