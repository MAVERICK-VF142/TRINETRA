"""recording"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "exports",
        sa.Column("camera_id", sa.Uuid(), nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=True),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("state", sa.String(length=8), nullable=False),
        sa.Column("detail", sa.String(length=300), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=True),
        sa.Column("size", sa.BigInteger(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_exports_author_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
            name=op.f("fk_exports_camera_id_cameras"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name=op.f("fk_exports_incident_id_incidents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exports")),
    )
    op.create_index(op.f("ix_exports_camera_id"), "exports", ["camera_id"], unique=False)
    op.create_index(op.f("ix_exports_incident_id"), "exports", ["incident_id"], unique=False)
    op.create_table(
        "footage",
        sa.Column("camera_id", sa.Uuid(), nullable=False),
        sa.Column("file", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("header", sa.Integer(), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("writing", sa.Boolean(), nullable=False),
        sa.Column("undecided", sa.Boolean(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_because", sa.String(length=16), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
            name=op.f("fk_footage_camera_id_cameras"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_footage")),
        sa.UniqueConstraint("camera_id", "file", name=op.f("uq_footage_camera_id")),
    )
    op.create_index(
        "ix_footage_camera_started", "footage", ["camera_id", "started_at"], unique=False
    )
    op.create_index("ix_footage_deleted_at", "footage", ["deleted_at"], unique=False)
    op.create_index(
        "ix_footage_ended_present",
        "footage",
        ["ended_at"],
        unique=False,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.add_column(
        "cameras",
        sa.Column("record_mode", sa.String(length=8), nullable=False, server_default="off"),
    )
    op.alter_column("cameras", "record_mode", server_default=None)
    op.add_column(
        "sites", sa.Column("footage_keep_days", sa.Integer(), nullable=False, server_default="7")
    )
    op.alter_column("sites", "footage_keep_days", server_default=None)


def downgrade() -> None:
    op.drop_column("sites", "footage_keep_days")
    op.drop_column("cameras", "record_mode")
    op.drop_index(
        "ix_footage_ended_present",
        table_name="footage",
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.drop_index("ix_footage_deleted_at", table_name="footage")
    op.drop_index("ix_footage_camera_started", table_name="footage")
    op.drop_table("footage")
    op.drop_index(op.f("ix_exports_incident_id"), table_name="exports")
    op.drop_index(op.f("ix_exports_camera_id"), table_name="exports")
    op.drop_table("exports")
