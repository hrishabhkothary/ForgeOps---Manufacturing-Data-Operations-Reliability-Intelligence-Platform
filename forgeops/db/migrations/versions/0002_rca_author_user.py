"""record the RCA author's user id (separation of duties for approval)

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-28 12:30:00+00:00

Adds ``rca_reports.author_user_id`` so that an RCA can never be approved by the user who created it. The column is
nullable: RCAs created before this migration keep NULL and are checked by author name instead.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("rca_reports", sa.Column("author_user_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        "fk_rca_reports_author_user_id", "rca_reports", "users", ["author_user_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    op.drop_constraint("fk_rca_reports_author_user_id", "rca_reports", type_="foreignkey")
    op.drop_column("rca_reports", "author_user_id")
