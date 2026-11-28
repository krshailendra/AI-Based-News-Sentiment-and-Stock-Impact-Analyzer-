"""documents_fts: SQLite FTS5 index for keyword search (spec 5).

rowid = documents.id. Filings index title + extracted attachment text; media and
regulator items index title + snippet only (full articles are never stored).
Written by hand: autogenerate does not handle virtual tables.

Revision ID: 9c4d1a7e2b55
Revises: 7b1c2e9f4a10
Create Date: 2026-11-27 22:20:00
"""
from collections.abc import Sequence

from alembic import op

revision: str = "9c4d1a7e2b55"
down_revision: str | Sequence[str] | None = "7b1c2e9f4a10"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if op.get_bind().dialect.name != "sqlite":
        return          # Postgres would use a tsvector column instead (not needed for this POC)
    op.execute("CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5("
               "title, body, tokenize = 'porter unicode61 remove_diacritics 2')")


def downgrade() -> None:
    if op.get_bind().dialect.name != "sqlite":
        return
    op.execute("DROP TABLE IF EXISTS documents_fts")
