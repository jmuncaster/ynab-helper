"""add_statement_inbox_table

Revision ID: d1ce4cf6693e
Revises: 32a03db89ca9
Create Date: 2026-02-15 14:45:56.129153

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "d1ce4cf6693e"
down_revision: Union[str, Sequence[str], None] = "32a03db89ca9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema: create statementinbox table and migrate data from account.statement_inbox."""
    # 1. Create the new table
    op.create_table(
        "statementinbox",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("account_id", sa.String(), nullable=False),
        sa.Column("inbox_path", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("statementinbox", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_statementinbox_account_id"), ["account_id"], unique=False)

    # 2. Migrate existing account.statement_inbox values into the new table
    conn = op.get_bind()
    accounts = conn.execute(
        sa.text("SELECT id, statement_inbox FROM account WHERE statement_inbox IS NOT NULL AND statement_inbox != ''")
    )
    for row in accounts:
        conn.execute(
            sa.text("INSERT INTO statementinbox (account_id, inbox_path) VALUES (:account_id, :inbox_path)"),
            {"account_id": row[0], "inbox_path": row[1]},
        )

    # 3. Drop the legacy statement_inbox column from account
    with op.batch_alter_table("account", schema=None) as batch_op:
        batch_op.drop_column("statement_inbox")


def downgrade() -> None:
    """Downgrade schema: restore account.statement_inbox column and move data back."""
    # 1. Re-add the legacy column
    with op.batch_alter_table("account", schema=None) as batch_op:
        batch_op.add_column(sa.Column("statement_inbox", sa.String(), nullable=True))

    # 2. Migrate data back (take the first inbox path per account)
    conn = op.get_bind()
    rows = conn.execute(sa.text("SELECT DISTINCT account_id, inbox_path FROM statementinbox"))
    seen: set[str] = set()
    for row in rows:
        if row[0] not in seen:
            conn.execute(
                sa.text("UPDATE account SET statement_inbox = :path WHERE id = :aid"),
                {"path": row[1], "aid": row[0]},
            )
            seen.add(row[0])

    # 3. Drop the new table
    with op.batch_alter_table("statementinbox", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_statementinbox_account_id"))
    op.drop_table("statementinbox")
