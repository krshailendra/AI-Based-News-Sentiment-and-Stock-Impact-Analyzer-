"""alerts: CHECK constraints for sector-level alerts

Autogenerate does not compare CHECK constraints, so this one is written by hand.

Revision ID: 7b1c2e9f4a10
Revises: 6f27d0fd0759
Create Date: 2026-11-27 22:15:00
"""
from collections.abc import Sequence

from alembic import op

revision: str = "7b1c2e9f4a10"
down_revision: str | Sequence[str] | None = "6f27d0fd0759"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("alerts", schema=None) as batch_op:
        batch_op.drop_constraint("ck_alert_link_kind", type_="check")
        batch_op.create_check_constraint("ck_alert_link_kind", "link_kind IN ('direct', 'sector_exposed', 'sector')")
        batch_op.create_check_constraint("ck_alert_target", "symbol IS NOT NULL OR sector IS NOT NULL")


def downgrade() -> None:
    with op.batch_alter_table("alerts", schema=None) as batch_op:
        batch_op.drop_constraint("ck_alert_target", type_="check")
        batch_op.drop_constraint("ck_alert_link_kind", type_="check")
        batch_op.create_check_constraint("ck_alert_link_kind", "link_kind IN ('direct', 'sector_exposed')")
