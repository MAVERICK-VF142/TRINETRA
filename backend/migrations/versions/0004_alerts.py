"""alerts, incidents, vehicles and site plans"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "incidents",
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name=op.f("fk_incidents_site_id_sites"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incidents")),
        sa.UniqueConstraint("site_id", "number", name=op.f("uq_incidents_site_id")),
    )
    op.create_table(
        "site_plans",
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("media_type", sa.String(length=20), nullable=False),
        sa.Column("image", sa.LargeBinary(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name=op.f("fk_site_plans_site_id_sites"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_site_plans")),
        sa.UniqueConstraint("site_id", "name", name=op.f("uq_site_plans_site_id")),
    )
    op.create_table(
        "incident_entries",
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("author_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("text", sa.String(length=5000), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["author_id"], ["users.id"], name=op.f("fk_incident_entries_author_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name=op.f("fk_incident_entries_incident_id_incidents"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_incident_entries")),
    )
    op.create_index(
        op.f("ix_incident_entries_incident_id"), "incident_entries", ["incident_id"], unique=False
    )
    op.create_table(
        "rules",
        sa.Column("camera_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("severity", sa.String(length=8), nullable=False),
        sa.Column("points", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("people", sa.Boolean(), nullable=False),
        sa.Column("vehicles", sa.Boolean(), nullable=False),
        sa.Column("seconds", sa.Integer(), nullable=True),
        sa.Column("count", sa.Integer(), nullable=True),
        sa.Column("direction", sa.String(length=8), nullable=False),
        sa.Column("days", postgresql.ARRAY(sa.SmallInteger()), nullable=False),
        sa.Column("starts", sa.Time(), nullable=True),
        sa.Column("ends", sa.Time(), nullable=True),
        sa.Column("quiet_minutes", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
            name=op.f("fk_rules_camera_id_cameras"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rules")),
    )
    op.create_index(op.f("ix_rules_camera_id"), "rules", ["camera_id"], unique=False)
    op.create_table(
        "alerts",
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("camera_id", sa.Uuid(), nullable=False),
        sa.Column("rule_id", sa.Uuid(), nullable=True),
        sa.Column("rule_name", sa.String(length=120), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("severity", sa.String(length=8), nullable=False),
        sa.Column("state", sa.String(length=8), nullable=False),
        sa.Column("first_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("times", sa.Integer(), nullable=False),
        sa.Column("detail", sa.String(length=300), nullable=True),
        sa.Column("picture", sa.LargeBinary(), nullable=True),
        sa.Column("handler_id", sa.Uuid(), nullable=True),
        sa.Column("outcome", sa.String(length=16), nullable=True),
        sa.Column("note", sa.String(length=2000), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("incident_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["camera_id"],
            ["cameras.id"],
            name=op.f("fk_alerts_camera_id_cameras"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["handler_id"], ["users.id"], name=op.f("fk_alerts_handler_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["incidents.id"],
            name=op.f("fk_alerts_incident_id_incidents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["rule_id"], ["rules.id"], name=op.f("fk_alerts_rule_id_rules"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name=op.f("fk_alerts_site_id_sites"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alerts")),
    )
    op.create_index("ix_alerts_camera_id", "alerts", ["camera_id"], unique=False)
    op.create_index("ix_alerts_incident_id", "alerts", ["incident_id"], unique=False)
    op.create_index("ix_alerts_rule_last", "alerts", ["rule_id", "last_at"], unique=False)
    op.create_index("ix_alerts_site_last", "alerts", ["site_id", "last_at"], unique=False)
    op.create_table(
        "alert_emails",
        sa.Column("alert_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["alert_id"],
            ["alerts.id"],
            name=op.f("fk_alert_emails_alert_id_alerts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_alert_emails_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert_emails")),
    )
    op.create_index("ix_alert_emails_due_at", "alert_emails", ["due_at"], unique=False)
    op.create_table(
        "alert_events",
        sa.Column("alert_id", sa.Uuid(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sighting_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["alert_id"],
            ["alerts.id"],
            name=op.f("fk_alert_events_alert_id_alerts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["sighting_id"],
            ["sightings.id"],
            name=op.f("fk_alert_events_sighting_id_sightings"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_alert_events")),
    )
    op.create_index("ix_alert_events_alert_at", "alert_events", ["alert_id", "at"], unique=False)
    op.create_index("ix_alert_events_sighting_id", "alert_events", ["sighting_id"], unique=False)
    op.add_column(
        "cameras",
        sa.Column("detect_vehicles", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.alter_column("cameras", "detect_vehicles", server_default=None)
    op.add_column("cameras", sa.Column("plan_id", sa.Uuid(), nullable=True))
    op.add_column("cameras", sa.Column("plan_x", sa.Double(), nullable=True))
    op.add_column("cameras", sa.Column("plan_y", sa.Double(), nullable=True))
    op.create_index(op.f("ix_cameras_plan_id"), "cameras", ["plan_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_cameras_plan_id_site_plans"),
        "cameras",
        "site_plans",
        ["plan_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column(
        "sightings", sa.Column("kind", sa.String(length=8), nullable=False, server_default="person")
    )
    op.alter_column("sightings", "kind", server_default=None)
    op.add_column(
        "sites", sa.Column("alert_keep_days", sa.Integer(), nullable=False, server_default="30")
    )
    op.alter_column("sites", "alert_keep_days", server_default=None)
    op.add_column(
        "sites", sa.Column("last_incident_number", sa.Integer(), nullable=False, server_default="0")
    )
    op.alter_column("sites", "last_incident_number", server_default=None)
    op.add_column("users", sa.Column("alert_email", sa.String(length=8), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "alert_email")
    op.drop_column("sites", "last_incident_number")
    op.drop_column("sites", "alert_keep_days")
    op.drop_column("sightings", "kind")
    op.drop_constraint(op.f("fk_cameras_plan_id_site_plans"), "cameras", type_="foreignkey")
    op.drop_index(op.f("ix_cameras_plan_id"), table_name="cameras")
    op.drop_column("cameras", "plan_y")
    op.drop_column("cameras", "plan_x")
    op.drop_column("cameras", "plan_id")
    op.drop_column("cameras", "detect_vehicles")
    op.drop_index("ix_alert_events_sighting_id", table_name="alert_events")
    op.drop_index("ix_alert_events_alert_at", table_name="alert_events")
    op.drop_table("alert_events")
    op.drop_index("ix_alert_emails_due_at", table_name="alert_emails")
    op.drop_table("alert_emails")
    op.drop_index("ix_alerts_site_last", table_name="alerts")
    op.drop_index("ix_alerts_rule_last", table_name="alerts")
    op.drop_index("ix_alerts_incident_id", table_name="alerts")
    op.drop_index("ix_alerts_camera_id", table_name="alerts")
    op.drop_table("alerts")
    op.drop_index(op.f("ix_rules_camera_id"), table_name="rules")
    op.drop_table("rules")
    op.drop_index(op.f("ix_incident_entries_incident_id"), table_name="incident_entries")
    op.drop_table("incident_entries")
    op.drop_table("site_plans")
    op.drop_table("incidents")
