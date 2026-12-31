"""count changes to who is who at a site"""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sites", sa.Column("people_version", sa.Integer(), nullable=False, server_default="0")
    )
    op.alter_column("sites", "people_version", server_default=None)


def downgrade() -> None:
    op.drop_column("sites", "people_version")
