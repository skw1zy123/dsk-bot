"""Create the initial NEXUS schema.

The first revision uses the declarative metadata as the source of truth. Future
schema changes should be separate, explicit Alembic revisions; do not edit a
revision that has already been applied to a running bot.
"""

from alembic import op
from nexus.database.models import Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
