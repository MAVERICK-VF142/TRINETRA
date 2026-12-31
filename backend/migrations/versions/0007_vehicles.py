"""vehicle types and number plates"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rules",
        sa.Column(
            "plates", postgresql.ARRAY(sa.String(length=16)), nullable=False, server_default="{}"
        ),
    )
    op.alter_column("rules", "plates", server_default=None)
    op.add_column(
        "rules",
        sa.Column("plate_mode", sa.String(length=8), nullable=False, server_default="listed"),
    )
    op.alter_column("rules", "plate_mode", server_default=None)
    op.add_column("sightings", sa.Column("vehicle", sa.String(length=12), nullable=True))
    op.add_column("sightings", sa.Column("plate", sa.String(length=16), nullable=True))
    op.add_column("sightings", sa.Column("plate_score", sa.Double(), nullable=True))
    op.create_index(
        "ix_sightings_plate",
        "sightings",
        ["plate"],
        unique=False,
        postgresql_where=sa.text("plate IS NOT NULL"),
    )
    op.add_column(
        "sites", sa.Column("plates_enabled", sa.Boolean(), nullable=False, server_default="false")
    )
    op.alter_column("sites", "plates_enabled", server_default=None)
    op.add_column(
        "sites", sa.Column("plates_keep_hours", sa.Integer(), nullable=False, server_default="24")
    )
    op.alter_column("sites", "plates_keep_hours", server_default=None)


def downgrade() -> None:
    op.drop_column("sites", "plates_keep_hours")
    op.drop_column("sites", "plates_enabled")
    op.drop_index(
        "ix_sightings_plate", table_name="sightings", postgresql_where=sa.text("plate IS NOT NULL")
    )
    op.drop_column("sightings", "plate_score")
    op.drop_column("sightings", "plate")
    op.drop_column("sightings", "vehicle")
    op.drop_column("rules", "plate_mode")
    op.drop_column("rules", "plates")
