from alembic import context

import godseye.alerts.models
import godseye.audit.models
import godseye.auth.models
import godseye.cameras.models
import godseye.footage.models
import godseye.gateways.models
import godseye.incidents.models
import godseye.people.models
import godseye.sites.models
import godseye.streams.models  # noqa: F401  (imports register the tables)
from godseye.core.db import Base, get_engine

with get_engine().connect() as connection:
    context.configure(
        connection=connection, target_metadata=Base.metadata, compare_server_default=True
    )
    with context.begin_transaction():
        context.run_migrations()
