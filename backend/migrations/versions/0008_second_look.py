"""remember whom an operator ruled out"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("sightings", sa.Column("not_person_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_sightings_not_person_id_persons"),
        "sightings",
        "persons",
        ["not_person_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_sightings_not_person_id_persons"), "sightings", type_="foreignkey")
    op.drop_column("sightings", "not_person_id")
