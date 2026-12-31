"""gateways"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


# Notes every changed row that the centre must hear about. Does nothing unless this database
# belongs to a gateway.
FUNCTION = """
CREATE SEQUENCE gateway_outbox_version;
CREATE FUNCTION note_for_centre() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    item text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM gateway_link) THEN
        RETURN NULL;
    END IF;
    IF TG_OP = 'DELETE' THEN
        EXECUTE format('SELECT ($1).%I::text', TG_ARGV[2]) INTO item USING OLD;
    ELSE
        EXECUTE format('SELECT ($1).%I::text', TG_ARGV[2]) INTO item USING NEW;
    END IF;
    INSERT INTO gateway_outbox (kind, row_id, rank, gone, version)
    VALUES (TG_ARGV[0], item, TG_ARGV[1]::int, TG_OP = 'DELETE', nextval('gateway_outbox_version'))
    ON CONFLICT (kind, row_id) DO UPDATE SET gone = excluded.gone, version = excluded.version;
    RETURN NULL;
END $$;
"""

# What is sent, in the order of arrival: kind, table, key, and when.
SENT = (
    ("persons", "persons", "id", "INSERT OR UPDATE OR DELETE"),
    ("sightings", "sightings", "id", "INSERT OR UPDATE OR DELETE"),
    ("sighting_pictures", "sightings", "id", None),
    ("alerts", "alerts", "id", "INSERT OR UPDATE"),
    ("alert_pictures", "alerts", "id", None),
    ("alert_events", "alert_events", "id", "INSERT"),
    ("camera_status", "camera_status", "camera_id", "INSERT OR UPDATE"),
    ("state_changes", "camera_state_changes", "id", "INSERT"),
    ("footage", "footage", "id", "INSERT OR UPDATE OR DELETE"),
)


def triggers():
    for rank, (kind, table, key, when) in enumerate(SENT):
        call = f"EXECUTE FUNCTION note_for_centre('{kind}', '{rank}', '{key}')"
        on = f"ON {table} FOR EACH ROW"
        if when:
            yield f"CREATE TRIGGER centre_{kind} AFTER {when} {on} {call}"
            continue
        # Pictures are large, so they go only when they change.
        yield (
            f"CREATE TRIGGER centre_{kind}_new AFTER INSERT {on} "
            f"WHEN (NEW.picture IS NOT NULL) {call}"
        )
        yield (
            f"CREATE TRIGGER centre_{kind} AFTER UPDATE {on} "
            f"WHEN (OLD.picture IS DISTINCT FROM NEW.picture) {call}"
        )


def upgrade() -> None:
    op.create_table(
        "gateway_link",
        sa.Column("gateway_id", sa.Uuid(), nullable=False),
        sa.Column("sequence", sa.BigInteger(), nullable=False),
        sa.Column("last_command", sa.BigInteger(), nullable=False),
        sa.Column("results", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("config_version", sa.String(length=64), nullable=False),
        sa.Column("connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("gateway_id", name=op.f("pk_gateway_link")),
    )
    op.create_table(
        "gateway_outbox",
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("row_id", sa.String(length=36), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("gone", sa.Boolean(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("kind", "row_id", name=op.f("pk_gateway_outbox")),
        sa.UniqueConstraint("version", name=op.f("uq_gateway_outbox_version")),
    )
    op.create_index(
        "ix_gateway_outbox_order", "gateway_outbox", ["gone", "rank", "version"], unique=False
    )
    op.create_table(
        "gateways",
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_sequence", sa.BigInteger(), nullable=False),
        sa.Column("last_command", sa.BigInteger(), nullable=False),
        sa.Column("report", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["site_id"], ["sites.id"], name=op.f("fk_gateways_site_id_sites"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gateways")),
        sa.UniqueConstraint("site_id", name=op.f("uq_gateways_site_id")),
    )
    op.create_table(
        "gateway_commands",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("gateway_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("body", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(
            ["gateway_id"],
            ["gateways.id"],
            name=op.f("fk_gateway_commands_gateway_id_gateways"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gateway_commands")),
    )
    op.create_index(
        "ix_gateway_commands_gateway_id", "gateway_commands", ["gateway_id", "id"], unique=False
    )
    op.create_table(
        "gateway_wishes",
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("item_id", sa.Uuid(), nullable=False),
        sa.Column("gateway_id", sa.Uuid(), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["gateway_id"],
            ["gateways.id"],
            name=op.f("fk_gateway_wishes_gateway_id_gateways"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("kind", "item_id", name=op.f("pk_gateway_wishes")),
    )
    op.create_index(
        op.f("ix_gateway_wishes_gateway_id"), "gateway_wishes", ["gateway_id"], unique=False
    )
    op.add_column(
        "footage", sa.Column("at_site", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.alter_column("footage", "at_site", server_default=None)
    op.execute(FUNCTION)
    for statement in triggers():
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP FUNCTION note_for_centre() CASCADE")
    op.execute("DROP SEQUENCE gateway_outbox_version")
    op.drop_column("footage", "at_site")
    op.drop_index(op.f("ix_gateway_wishes_gateway_id"), table_name="gateway_wishes")
    op.drop_table("gateway_wishes")
    op.drop_index("ix_gateway_commands_gateway_id", table_name="gateway_commands")
    op.drop_table("gateway_commands")
    op.drop_table("gateways")
    op.drop_index("ix_gateway_outbox_order", table_name="gateway_outbox")
    op.drop_table("gateway_outbox")
    op.drop_table("gateway_link")
