"""add fulltext index on products.name

Revision ID: b0001_fulltext
Revises: ac129b6d7791
Create Date: 2026-04-05
"""
from typing import Sequence, Union

from alembic import op

revision: str = "b0001_fulltext"
down_revision: Union[str, None] = "ac129b6d7791"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE FULLTEXT INDEX idx_products_name_ft ON products(name)")


def downgrade() -> None:
    op.execute("DROP INDEX idx_products_name_ft ON products")
