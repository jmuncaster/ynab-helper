"""Database module using SQLModel."""

from pathlib import Path

from sqlmodel import Field, Session, SQLModel, create_engine, select


def get_db_path() -> Path:
    """Get the path to the database file."""
    config_dir = Path.home() / ".config" / "ynab-helper"
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir / "config.db"


def get_engine():
    """Get the SQLAlchemy engine."""
    db_path = get_db_path()
    return create_engine(f"sqlite:///{db_path}")


# Models
class Preference(SQLModel, table=True):
    """Key-value preferences store."""

    key: str = Field(primary_key=True)
    value: str


class Account(SQLModel, table=True):
    """YNAB account with local settings."""

    id: str = Field(primary_key=True)
    budget_id: str
    name: str
    statement_inbox: str | None = None


# Initialize database
def init_db() -> None:
    """Create all tables."""
    SQLModel.metadata.create_all(get_engine())


# Preference functions
def get_preference(key: str, default: str | None = None) -> str | None:
    """Get a preference value."""
    with Session(get_engine()) as session:
        pref = session.get(Preference, key)
        return pref.value if pref else default


def set_preference(key: str, value: str) -> None:
    """Set a preference value."""
    with Session(get_engine()) as session:
        pref = session.get(Preference, key)
        if pref:
            pref.value = value
        else:
            pref = Preference(key=key, value=value)
            session.add(pref)
        session.commit()


def delete_preference(key: str) -> bool:
    """Delete a preference. Returns True if it existed."""
    with Session(get_engine()) as session:
        pref = session.get(Preference, key)
        if pref:
            session.delete(pref)
            session.commit()
            return True
        return False


def get_all_preferences() -> dict[str, str]:
    """Get all preferences as a dictionary."""
    with Session(get_engine()) as session:
        prefs = session.exec(select(Preference)).all()
        return {p.key: p.value for p in prefs}


# Convenience functions for common preferences
def get_default_budget() -> str | None:
    """Get the default budget name or ID."""
    return get_preference("default_budget")


def set_default_budget(budget: str) -> None:
    """Set the default budget name or ID."""
    set_preference("default_budget", budget)


def get_working_dir() -> Path:
    """Get the working directory for temporary files."""
    custom = get_preference("working_dir")
    if custom:
        path = Path(custom)
        path.mkdir(parents=True, exist_ok=True)
        return path
    # Default to config dir / work
    work_dir = Path.home() / ".config" / "ynab-helper" / "work"
    work_dir.mkdir(parents=True, exist_ok=True)
    return work_dir


def set_working_dir(path: str) -> None:
    """Set the working directory."""
    set_preference("working_dir", path)


# Account functions
def sync_accounts(accounts: list[tuple[str, str, str]]) -> int:
    """Sync accounts from YNAB. Each tuple is (id, budget_id, name).

    Returns the number of accounts synced.
    """
    with Session(get_engine()) as session:
        for account_id, budget_id, name in accounts:
            existing = session.get(Account, account_id)
            if existing:
                existing.budget_id = budget_id
                existing.name = name
            else:
                session.add(Account(id=account_id, budget_id=budget_id, name=name))
        session.commit()
    return len(accounts)


def get_local_accounts(budget_id: str | None = None) -> list[Account]:
    """Get all locally stored accounts, optionally filtered by budget."""
    with Session(get_engine()) as session:
        if budget_id:
            stmt = select(Account).where(Account.budget_id == budget_id)
        else:
            stmt = select(Account)
        return list(session.exec(stmt).all())


def get_account_by_id(account_id: str) -> Account | None:
    """Get a single account by ID."""
    with Session(get_engine()) as session:
        return session.get(Account, account_id)


def set_statement_inbox(account_id: str, inbox_path: str | None) -> bool:
    """Set the statement inbox path for an account. Returns True if account exists."""
    with Session(get_engine()) as session:
        account = session.get(Account, account_id)
        if account:
            account.statement_inbox = inbox_path
            session.commit()
            return True
        return False
