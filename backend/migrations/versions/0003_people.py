"""people and re-identification"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "cameras",
        sa.Column("detect_people", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("cameras", "detect_people", server_default=None)
    op.add_column(
        "sites", sa.Column("reid_enabled", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column(
        "sites", sa.Column("reid_keep_hours", sa.Integer(), nullable=False, server_default="24")
    )
    op.add_column(
        "sites", sa.Column("last_person_number", sa.Integer(), nullable=False, server_default="0")
    )
    for name in ("reid_enabled", "reid_keep_hours", "last_person_number"):
        op.alter_column("sites", name, server_default=None)
    op.create_table(
        "live_boxes",
        sa.Column("camera_id", sa.Uuid(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("boxes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
            name=op.f("fk_live_boxes_camera_id_cameras"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("camera_id", name=op.f("pk_live_boxes")),
    )
    op.create_table(
        "persons",
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name=op.f("fk_persons_site_id_sites"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_persons")),
        sa.UniqueConstraint("site_id", "number", name=op.f("uq_persons_site_id")),
    )
    op.create_table(
        "sightings",
        sa.Column("camera_id", sa.Uuid(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("match_score", sa.Float(), nullable=True),
        sa.Column("suggested_person_id", sa.Uuid(), nullable=True),
        sa.Column("suggested_score", sa.Float(), nullable=True),
        sa.Column("corrected", sa.Boolean(), nullable=False),
        sa.Column("vector", sa.LargeBinary(), nullable=True),
        sa.Column("picture", sa.LargeBinary(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
            name=op.f("fk_sightings_camera_id_cameras"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["person_id"],
            ["persons.id"],
            name=op.f("fk_sightings_person_id_persons"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["suggested_person_id"],
            ["persons.id"],
            name=op.f("fk_sightings_suggested_person_id_persons"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sightings")),
    )
    op.create_index("ix_sightings_camera_started", "sightings", ["camera_id", "started_at"])
    op.create_index("ix_sightings_person_id", "sightings", ["person_id"])
    op.create_index("ix_sightings_ended_at", "sightings", ["ended_at"])


def downgrade() -> None:
    op.drop_table("sightings")
    op.drop_table("persons")
    op.drop_table("live_boxes")
    for name in ("last_person_number", "reid_keep_hours", "reid_enabled"):
        op.drop_column("sites", name)
    op.drop_column("cameras", "detect_people")
