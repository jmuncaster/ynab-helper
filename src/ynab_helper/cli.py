"""YNAB Helper CLI."""

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated

import typer
from environs import Env
from rich.console import Console
from rich.table import Table
from thefuzz import fuzz, process

from ynab_helper import db
from ynab_helper.client import Account, Transaction, YNABClient, YNABError

env = Env()
env.read_env()

console = Console()
err_console = Console(stderr=True)

app = typer.Typer(help="CLI tool to help reconcile YNAB accounts", no_args_is_help=True)
config_app = typer.Typer(help="Manage configuration and preferences")
app.add_typer(config_app, name="config")
local_app = typer.Typer(help="Manage local account data")
app.add_typer(local_app, name="local")
statements_app = typer.Typer(help="Work with PDF statements")
app.add_typer(statements_app, name="statements")


def get_client() -> YNABClient:
    """Get a YNAB client using the API token from environment."""
    token = env.str("YNAB_API_TOKEN", default=None)
    if not token:
        err_console.print("[red]Error:[/red] YNAB_API_TOKEN not set in environment or .env file")
        raise typer.Exit(1)
    return YNABClient(token)


def get_budget_or_default(budget: str | None) -> str | None:
    """Get the provided budget or fall back to the default."""
    if budget:
        return budget
    return db.get_default_budget()


def _require_or_help(ctx: typer.Context, **kwargs: str | None) -> dict[str, str]:
    """Check required options and show help if any are missing."""
    missing = [k for k, v in kwargs.items() if v is None]
    if missing:
        typer.echo(ctx.get_help())
        raise typer.Exit(0)
    return {k: v for k, v in kwargs.items() if v is not None}


def resolve_budget_id(client: YNABClient, budget: str) -> str:
    """Resolve a budget name or ID to an ID."""
    # If it looks like a UUID, use it directly
    if len(budget) == 36 and budget.count("-") == 4:
        return budget
    # Otherwise, look up by name
    found = client.get_budget_by_name(budget)
    if not found:
        err_console.print(f"[red]Error:[/red] Budget '{budget}' not found")
        raise typer.Exit(1)
    return found.id


def resolve_account_id(client: YNABClient, budget_id: str, account: str) -> str:
    """Resolve an account name or ID to an ID."""
    # If it looks like a UUID, use it directly
    if len(account) == 36 and account.count("-") == 4:
        return account
    # Otherwise, look up by name
    found = client.get_account_by_name(budget_id, account)
    if not found:
        err_console.print(f"[red]Error:[/red] Account '{account}' not found")
        raise typer.Exit(1)
    return found.id


def fuzzy_find_account(accounts: list[Account], query: str, threshold: int = 60) -> Account | None:
    """Find an account by fuzzy matching on name. Returns best match above threshold."""
    if not accounts:
        return None

    # Try exact match first (case-insensitive)
    query_lower = query.lower()
    for account in accounts:
        if account.name.lower() == query_lower:
            return account

    # Fuzzy match
    account_names = [a.name for a in accounts]
    result = process.extractOne(query, account_names, scorer=fuzz.WRatio)
    if result and result[1] >= threshold:
        matched_name = result[0]
        for account in accounts:
            if account.name == matched_name:
                return account
    return None


def format_currency(amount: float) -> str:
    """Format a currency amount with color based on sign."""
    if amount < 0:
        return f"[red]${amount:,.2f}[/red]"
    elif amount > 0:
        return f"[green]${amount:,.2f}[/green]"
    return f"${amount:,.2f}"


@app.command()
def hello(name: str = "World") -> None:
    """Say hello - a simple test command."""
    console.print(f"[green]Hello,[/green] [bold]{name}[/bold]!")


@app.command()
def reconcile(
    ctx: typer.Context,
    budget: Annotated[str | None, typer.Option("--budget", "-b", help="Budget name or ID")] = None,
    account: Annotated[str | None, typer.Option("--account", "-a", help="Account name or ID")] = None,
) -> None:
    """Reconcile a YNAB account."""
    budget = get_budget_or_default(budget)
    opts = _require_or_help(ctx, budget=budget, account=account)
    try:
        with get_client() as client:
            budget_id = resolve_budget_id(client, opts["budget"])
            account_id = resolve_account_id(client, budget_id, opts["account"])
            console.print(
                f"[cyan]Reconciling[/cyan] account [bold]{opts['account']}[/bold] in budget [bold]{opts['budget']}[/bold]..."
            )
            console.print(f"  Budget ID: [dim]{budget_id}[/dim]")
            console.print(f"  Account ID: [dim]{account_id}[/dim]")
            console.print("[yellow]Reconciliation not yet implemented.[/yellow]")
    except YNABError as e:
        err_console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)


@app.command()
def budgets() -> None:
    """List all budgets."""
    try:
        with get_client() as client:
            budget_list = client.get_budgets()
            if not budget_list:
                console.print("[yellow]No budgets found.[/yellow]")
                return

            default_budget = db.get_default_budget()
            table = Table(title="Budgets")
            table.add_column("Name", style="cyan")
            table.add_column("ID", style="dim")
            table.add_column("Default", justify="center")

            for b in budget_list:
                is_default = "[green]*[/green]" if default_budget and b.name.lower() == default_budget.lower() else ""
                table.add_row(b.name, b.id, is_default)

            console.print(table)
    except YNABError as e:
        err_console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)


@app.command()
def accounts(
    ctx: typer.Context,
    budget: Annotated[str | None, typer.Option("--budget", "-b", help="Budget name or ID")] = None,
    show_all: Annotated[bool, typer.Option("--all", "-a", help="Show all accounts (including tracking)")] = False,
    show_closed: Annotated[bool, typer.Option("--closed", help="Show closed accounts")] = False,
) -> None:
    """List accounts in a budget. Shows only budget accounts by default."""
    budget = get_budget_or_default(budget)
    opts = _require_or_help(ctx, budget=budget)
    try:
        with get_client() as client:
            budget_id = resolve_budget_id(client, opts["budget"])
            account_list = client.get_accounts(budget_id)

            # Filter by on_budget unless --all is specified
            if not show_all:
                account_list = [a for a in account_list if a.on_budget]
            if not show_closed:
                account_list = [a for a in account_list if not a.closed]
            if not account_list:
                console.print("[yellow]No accounts found.[/yellow]")
                return

            title_suffix = "" if show_all else " (Budget)"
            table = Table(title=f"Accounts in {opts['budget']}{title_suffix}")
            table.add_column("Name", style="cyan")
            table.add_column("Type", style="dim")
            table.add_column("Balance", justify="right")
            table.add_column("Cleared", justify="right")
            table.add_column("Uncleared", justify="right")
            if show_all:
                table.add_column("On Budget", justify="center")
            if show_closed:
                table.add_column("Status", justify="center")

            for a in account_list:
                row = [
                    a.name,
                    a.type,
                    format_currency(a.balance_dollars),
                    format_currency(a.cleared_balance_dollars),
                    format_currency(a.uncleared_balance_dollars),
                ]
                if show_all:
                    row.append("[green]yes[/green]" if a.on_budget else "[dim]no[/dim]")
                if show_closed:
                    row.append("[dim]closed[/dim]" if a.closed else "[green]open[/green]")
                table.add_row(*row)

            console.print(table)
    except YNABError as e:
        err_console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)


@app.command("recon-status")
def recon_status(
    ctx: typer.Context,
    budget: Annotated[str | None, typer.Option("--budget", "-b", help="Budget name or ID")] = None,
    show_all: Annotated[bool, typer.Option("--all", "-a", help="Show all accounts (including tracking)")] = False,
) -> None:
    """Show last reconciled transaction date for each account."""
    budget = get_budget_or_default(budget)
    opts = _require_or_help(ctx, budget=budget)
    try:
        with get_client() as client:
            budget_id = resolve_budget_id(client, opts["budget"])
            account_list = client.get_accounts(budget_id)

            # Filter
            if not show_all:
                account_list = [a for a in account_list if a.on_budget]
            account_list = [a for a in account_list if not a.closed]

            if not account_list:
                console.print("[yellow]No accounts found.[/yellow]")
                return

            # For each account, find last reconciled and oldest unreconciled transaction
            results: list[tuple[Account, str | None, str | None]] = []
            for account in account_list:
                txns = client.get_transactions(budget_id, account.id)

                reconciled = [t for t in txns if t.cleared == "reconciled"]
                unreconciled = [t for t in txns if t.cleared != "reconciled"]

                # Most recent reconciled transaction date
                last_reconciled_txn = None
                if reconciled:
                    reconciled.sort(key=lambda t: t.date, reverse=True)
                    last_reconciled_txn = reconciled[0].date

                # Oldest unreconciled transaction date
                oldest_unreconciled = None
                if unreconciled:
                    unreconciled.sort(key=lambda t: t.date)
                    oldest_unreconciled = unreconciled[0].date

                results.append((account, last_reconciled_txn, oldest_unreconciled))

            # Sort by last reconciled (oldest first - most stale at top)
            results.sort(key=lambda r: r[1] or "0000-00-00")

            table = Table(title=f"Reconciliation Status - {opts['budget']}")
            table.add_column("Account", style="cyan")
            table.add_column("Last Reconciled Txn", justify="center")
            table.add_column("Oldest Unreconciled", justify="center")
            table.add_column("Cleared Balance", justify="right")

            for account, last_recon_txn, oldest_unrecon in results:
                # Color code last reconciled based on age
                if last_recon_txn:
                    days_since = (datetime.now() - datetime.fromisoformat(last_recon_txn)).days
                    if days_since > 60:
                        last_recon_display = f"[red]{last_recon_txn}[/red]"
                    elif days_since > 30:
                        last_recon_display = f"[yellow]{last_recon_txn}[/yellow]"
                    else:
                        last_recon_display = f"[green]{last_recon_txn}[/green]"
                else:
                    last_recon_display = "[dim]Never[/dim]"

                # Oldest unreconciled
                if oldest_unrecon:
                    oldest_display = oldest_unrecon
                else:
                    oldest_display = "[green]✓ All reconciled[/green]"

                table.add_row(
                    account.name,
                    last_recon_display,
                    oldest_display,
                    format_currency(account.cleared_balance_dollars),
                )

            console.print(table)
    except YNABError as e:
        err_console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)


@app.command()
def transactions(
    ctx: typer.Context,
    account: Annotated[str, typer.Argument(help="Account name (fuzzy matched)")],
    budget: Annotated[str | None, typer.Option("--budget", "-b", help="Budget name or ID")] = None,
    month: Annotated[str | None, typer.Option("--month", "-m", help="Filter by month (YYYY-MM)")] = None,
    limit: Annotated[int, typer.Option("--limit", "-n", help="Limit number of transactions")] = 50,
    show_reconciled: Annotated[
        bool, typer.Option("--reconciled", "-r", help="Include reconciled transactions")
    ] = False,
) -> None:
    """List transactions for an account. Hides reconciled by default."""
    budget = get_budget_or_default(budget)
    if not budget:
        typer.echo(ctx.get_help())
        raise typer.Exit(0)

    try:
        with get_client() as client:
            budget_id = resolve_budget_id(client, budget)
            account_list = client.get_accounts(budget_id)

            # Fuzzy find the account
            matched_account = fuzzy_find_account(account_list, account)
            if not matched_account:
                err_console.print(f"[red]Error:[/red] No account matching '{account}' found")
                # Show available accounts as suggestions
                console.print("\n[dim]Available accounts:[/dim]")
                for a in account_list:
                    if not a.closed:
                        console.print(f"  [cyan]{a.name}[/cyan]")
                raise typer.Exit(1)

            # Show which account was matched
            if matched_account.name.lower() != account.lower():
                console.print(f"[dim]Matched account:[/dim] [cyan]{matched_account.name}[/cyan]\n")

            # Build since_date filter if month specified
            since_date = None
            until_date = None
            if month:
                try:
                    year, mon = month.split("-")
                    since_date = f"{year}-{mon}-01"
                    # Calculate end of month
                    mon_int = int(mon)
                    year_int = int(year)
                    if mon_int == 12:
                        until_date = f"{year_int + 1}-01-01"
                    else:
                        until_date = f"{year_int}-{mon_int + 1:02d}-01"
                except ValueError:
                    err_console.print("[red]Error:[/red] Month must be in YYYY-MM format")
                    raise typer.Exit(1)

            # Get transactions
            txns = client.get_transactions(budget_id, matched_account.id, since_date=since_date)

            # Filter by end date if month specified
            if until_date:
                txns = [t for t in txns if t.date < until_date]

            # Filter out reconciled transactions unless requested
            if not show_reconciled:
                txns = [t for t in txns if t.cleared != "reconciled"]

            if not txns:
                console.print("[yellow]No transactions found.[/yellow]")
                return

            # Sort by date descending and limit
            txns = sorted(txns, key=lambda t: t.date, reverse=True)[:limit]

            title = f"Transactions for {matched_account.name}"
            if month:
                title += f" ({month})"
            table = Table(title=title)
            table.add_column("Date", style="dim")
            table.add_column("Payee", style="cyan")
            table.add_column("Category", style="dim")
            table.add_column("Memo", style="dim", max_width=30)
            table.add_column("Amount", justify="right")
            table.add_column("Status", justify="center")

            for t in txns:
                status = ""
                if t.cleared == "reconciled":
                    status = "[green]R[/green]"
                elif t.cleared == "cleared":
                    status = "[blue]C[/blue]"
                else:
                    status = "[yellow]U[/yellow]"

                table.add_row(
                    t.date,
                    t.payee_name or "[dim]—[/dim]",
                    t.category_name or "[dim]—[/dim]",
                    (t.memo[:27] + "...") if t.memo and len(t.memo) > 30 else (t.memo or ""),
                    format_currency(t.amount_dollars),
                    status,
                )

            console.print(table)
            console.print(f"[dim]Showing {len(txns)} of {len(txns)} transactions[/dim]")

    except YNABError as e:
        err_console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)


# Config subcommands
@config_app.command("show")
def config_show() -> None:
    """Show all configuration values."""
    prefs = db.get_all_preferences()
    if not prefs:
        console.print("[yellow]No configuration set.[/yellow]")
        console.print(f"[dim]Config file: {db.get_db_path()}[/dim]")
        return

    table = Table(title="Configuration")
    table.add_column("Key", style="cyan")
    table.add_column("Value", style="green")

    for key, value in sorted(prefs.items()):
        table.add_row(key, value)

    console.print(table)
    console.print(f"[dim]Config file: {db.get_db_path()}[/dim]")


@config_app.command("get")
def config_get(key: str) -> None:
    """Get a configuration value."""
    value = db.get_preference(key)
    if value is None:
        err_console.print(f"[yellow]No value set for '{key}'[/yellow]")
        raise typer.Exit(1)
    console.print(value)


@config_app.command("set")
def config_set(key: str, value: str) -> None:
    """Set a configuration value."""
    db.set_preference(key, value)
    console.print(f"[green]Set[/green] {key} = [bold]{value}[/bold]")


@config_app.command("unset")
def config_unset(key: str) -> None:
    """Remove a configuration value."""
    if db.delete_preference(key):
        console.print(f"[green]Removed[/green] '{key}'")
    else:
        console.print(f"[yellow]No value set for '{key}'[/yellow]")


@config_app.command("set-default-budget")
def config_set_default_budget(
    budget: Annotated[str, typer.Argument(help="Budget name or ID to use as default")],
) -> None:
    """Set the default budget (validates against YNAB API)."""
    try:
        with get_client() as client:
            # Validate the budget exists
            budget_obj = client.get_budget_by_name(budget)
            if budget_obj:
                db.set_default_budget(budget_obj.name)
                console.print(f"[green]Default budget set to:[/green] [bold]{budget_obj.name}[/bold]")
            else:
                # Try as UUID
                budgets_list = client.get_budgets()
                for b in budgets_list:
                    if b.id == budget:
                        db.set_default_budget(b.name)
                        console.print(f"[green]Default budget set to:[/green] [bold]{b.name}[/bold]")
                        return
                err_console.print(f"[red]Error:[/red] Budget '{budget}' not found")
                raise typer.Exit(1)
    except YNABError as e:
        err_console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)


# Local account subcommands
@local_app.command("sync")
def local_sync(
    budget: Annotated[str | None, typer.Option("--budget", "-b", help="Budget name or ID")] = None,
) -> None:
    """Sync accounts from YNAB to local database."""
    budget_name = get_budget_or_default(budget)
    if not budget_name:
        err_console.print("[red]Error:[/red] No budget specified and no default set")
        err_console.print("Use --budget or run: ynab config set-default-budget <budget>")
        raise typer.Exit(1)

    try:
        with get_client() as client:
            budget_id = resolve_budget_id(client, budget_name)
            accounts = client.get_accounts(budget_id)

            # Sync to local database
            account_tuples = [(a.id, budget_id, a.name) for a in accounts]
            count = db.sync_accounts(account_tuples)

            console.print(f"[green]Synced {count} accounts from YNAB[/green]")
    except YNABError as e:
        err_console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)


@local_app.command("list")
def local_list() -> None:
    """List locally stored accounts with their settings."""
    accounts = db.get_local_accounts()
    if not accounts:
        console.print("[yellow]No accounts synced yet.[/yellow]")
        console.print("Run: ynab local sync")
        return

    table = Table(title="Local Accounts", show_lines=True)
    table.add_column("Name", style="cyan", no_wrap=True)
    table.add_column("Statement Inboxes", style="dim")

    for account in accounts:
        inboxes = db.get_account_inboxes(account.id)
        if inboxes:
            inbox_display = "\n".join(inboxes)
        else:
            inbox_display = "[dim]-[/dim]"
        table.add_row(account.name, inbox_display)

    console.print(table)


@local_app.command("set-inbox")
def local_set_inbox(
    ctx: typer.Context,
    account: Annotated[str | None, typer.Argument(help="Account name (fuzzy match)")] = None,
    path: Annotated[str | None, typer.Option("--path", "-p", help="Path to statement inbox directory")] = None,
    remove: Annotated[bool, typer.Option("--remove", "-r", help="Remove the specified inbox path")] = False,
) -> None:
    """Add or remove a statement inbox directory for an account. Multiple paths are supported."""
    args = _require_or_help(ctx, account=account, path=path)
    account = args["account"]
    path = args["path"]

    # Get local accounts for fuzzy matching
    local_accounts = db.get_local_accounts()
    if not local_accounts:
        err_console.print("[red]Error:[/red] No accounts synced yet")
        err_console.print("Run: ynab local sync")
        raise typer.Exit(1)

    # Create Account-like objects for fuzzy matching
    class LocalAccount:
        def __init__(self, id: str, name: str):
            self.id = id
            self.name = name

    account_objs = [LocalAccount(a.id, a.name) for a in local_accounts]
    matched = fuzzy_find_account(account_objs, account)  # type: ignore[arg-type]

    if not matched:
        err_console.print(f"[red]Error:[/red] No account matching '{account}'")
        raise typer.Exit(1)

    inbox_path = Path(path).expanduser().resolve()

    if remove:
        if db.remove_statement_inbox(matched.id, str(inbox_path)):
            console.print(f"[green]Removed inbox for[/green] [cyan]{matched.name}[/cyan]")
            console.print(f"  ✗ {inbox_path}")
        else:
            err_console.print(f"[yellow]Path not found in inboxes for {matched.name}:[/yellow] {inbox_path}")
            raise typer.Exit(1)
    else:
        # Validate path exists
        if not inbox_path.is_dir():
            err_console.print(f"[red]Error:[/red] Directory does not exist: {inbox_path}")
            raise typer.Exit(1)

        if db.add_statement_inbox(matched.id, str(inbox_path)):
            console.print(f"[green]Added inbox for[/green] [cyan]{matched.name}[/cyan]")
            console.print(f"  + {inbox_path}")
        else:
            console.print(f"[yellow]Inbox already exists for {matched.name}:[/yellow] {inbox_path}")

    # Show current inboxes
    current = db.get_account_inboxes(matched.id)
    if current:
        console.print(f"\n[dim]Current inboxes for {matched.name}:[/dim]")
        for p in current:
            console.print(f"  [dim]→[/dim] {p}")
    else:
        console.print(f"\n[dim]No inboxes configured for {matched.name}[/dim]")


def extract_4digit_codes(text: str) -> list[str]:
    """Extract all 4-digit codes from a string."""
    return re.findall(r"\b\d{4}\b", text)


def match_dir_to_account(dir_name: str, accounts: list[db.Account]) -> tuple[db.Account | None, str]:
    """Match a directory name to an account. Returns (account, match_reason)."""
    # Try 4-digit code match first
    dir_codes = set(extract_4digit_codes(dir_name))
    if dir_codes:
        for account in accounts:
            account_codes = set(extract_4digit_codes(account.name))
            common = dir_codes & account_codes
            if common:
                return account, f"4-digit code: {', '.join(common)}"

    # Try fuzzy name match
    account_names = [a.name for a in accounts]
    result = process.extractOne(dir_name, account_names, scorer=fuzz.WRatio)
    if result and result[1] >= 60:
        matched_name = result[0]
        for account in accounts:
            if account.name == matched_name:
                return account, f"fuzzy match: {result[1]}%"

    return None, ""


@local_app.command("auto-match")
def local_auto_match(
    ctx: typer.Context,
    path: Annotated[str | None, typer.Argument(help="Root directory to search for PDF folders")] = None,
) -> None:
    """Auto-match directories containing PDFs to accounts and set statement inboxes."""
    args = _require_or_help(ctx, path=path)
    path = args["path"]

    root_path = Path(path).expanduser().resolve()
    if not root_path.is_dir():
        err_console.print(f"[red]Error:[/red] Not a directory: {root_path}")
        raise typer.Exit(1)

    # Get local accounts
    local_accounts = db.get_local_accounts()
    if not local_accounts:
        err_console.print("[red]Error:[/red] No accounts synced yet")
        err_console.print("Run: ynab local sync")
        raise typer.Exit(1)

    # Find all directories containing PDFs
    console.print(f"Searching for PDFs in {root_path}...")
    pdf_dirs: set[Path] = set()
    for pdf in root_path.rglob("*.pdf"):
        pdf_dirs.add(pdf.parent)

    if not pdf_dirs:
        console.print("[yellow]No directories containing PDFs found[/yellow]")
        return

    sorted_dirs = sorted(pdf_dirs)
    console.print(f"Found [cyan]{len(sorted_dirs)}[/cyan] directories containing PDFs\n")

    matched_count = 0
    skipped_count = 0

    for pdf_dir in sorted_dirs:
        # Use relative path from root for display
        rel_path = pdf_dir.relative_to(root_path)
        account, reason = match_dir_to_account(str(rel_path), local_accounts)

        if account:
            console.print(f"[cyan]{rel_path}[/cyan]")
            console.print(f"  → [green]{account.name}[/green] ({reason})")

            if typer.confirm("  Add as statement inbox?", default=True):
                db.add_statement_inbox(account.id, str(pdf_dir))
                console.print("  [green]✓ Saved[/green]\n")
                matched_count += 1
            else:
                console.print("  [dim]Skipped[/dim]\n")
                skipped_count += 1
        else:
            console.print(f"[dim]{rel_path}[/dim]")
            console.print("  [yellow]No match found[/yellow]\n")
            skipped_count += 1

    console.print(f"\n[green]Matched: {matched_count}[/green]  [dim]Skipped: {skipped_count}[/dim]")


# Statements subcommands


def match_pdf_to_account(pdf_path: Path, accounts: list[Account]) -> Account | None:
    """Match a PDF file to an account based on 4-digit code in folder name matching account name."""
    # Extract 4-digit codes from the path (folder names)
    path_codes: set[str] = set()
    for parent in pdf_path.parents:
        if parent.name:
            path_codes.update(extract_4digit_codes(parent.name))

    if not path_codes:
        return None

    # Find account with matching 4-digit code
    for account in accounts:
        account_codes = set(extract_4digit_codes(account.name))
        if path_codes & account_codes:  # Intersection - any matching code
            return account

    return None


@statements_app.command("list")
def statements_list(
    directory: Annotated[Path, typer.Argument(help="Root directory to search for PDFs")],
    budget: Annotated[str | None, typer.Option("--budget", "-b", help="Budget name or ID")] = None,
) -> None:
    """List all PDF files and match them to YNAB accounts."""
    if not directory.exists():
        err_console.print(f"[red]Error:[/red] Directory '{directory}' does not exist")
        raise typer.Exit(1)

    if not directory.is_dir():
        err_console.print(f"[red]Error:[/red] '{directory}' is not a directory")
        raise typer.Exit(1)

    # Find all PDFs recursively
    pdfs = sorted(directory.rglob("*.pdf"))

    if not pdfs:
        console.print("[yellow]No PDF files found.[/yellow]")
        return

    # Get accounts from YNAB
    budget = get_budget_or_default(budget)
    accounts: list[Account] = []
    if budget:
        try:
            with get_client() as client:
                budget_id = resolve_budget_id(client, budget)
                accounts = client.get_accounts(budget_id)
        except YNABError as e:
            err_console.print(f"[yellow]Warning:[/yellow] Could not fetch accounts: {e}")

    table = Table(title=f"PDF Statements in {directory}")
    table.add_column("#", style="dim", justify="right")
    table.add_column("File", style="cyan")
    table.add_column("Account")
    table.add_column("Modified", style="dim")

    matched_count = 0
    unmatched_count = 0
    for i, pdf in enumerate(pdfs, 1):
        # Get relative path from the search directory
        rel_path = pdf.relative_to(directory)

        # Format modification time
        stat = pdf.stat()
        mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d")

        # Try to match to an account via 4-digit code
        account_display = "[dim]—[/dim]"
        if accounts:
            matched_account = match_pdf_to_account(pdf, accounts)
            if matched_account:
                account_display = f"[green]{matched_account.name}[/green]"
                matched_count += 1
            else:
                account_display = "[dim]—[/dim]"
                unmatched_count += 1

        table.add_row(str(i), str(rel_path), account_display, mtime)

    console.print(table)
    if accounts:
        console.print(f"[dim]Found {len(pdfs)} PDFs: {matched_count} matched, {unmatched_count} unmatched[/dim]")
    else:
        console.print(f"[dim]Found {len(pdfs)} PDFs (set default budget to enable account matching)[/dim]")


@statements_app.command("read")
def statements_read(
    pdf_path: Annotated[Path, typer.Argument(help="Path to PDF statement")],
) -> None:
    """Read a PDF statement and extract text to a file in the working directory."""
    from pypdf import PdfReader

    if not pdf_path.exists():
        err_console.print(f"[red]Error:[/red] File '{pdf_path}' does not exist")
        raise typer.Exit(1)

    if not pdf_path.suffix.lower() == ".pdf":
        err_console.print(f"[red]Error:[/red] File '{pdf_path}' is not a PDF")
        raise typer.Exit(1)

    # Read PDF and extract text
    try:
        reader = PdfReader(pdf_path)
        text_parts = []
        for page_num, page in enumerate(reader.pages, 1):
            page_text = page.extract_text()
            if page_text:
                text_parts.append(f"--- Page {page_num} ---\n{page_text}")

        if not text_parts:
            err_console.print("[yellow]Warning:[/yellow] No text could be extracted from the PDF")
            raise typer.Exit(1)

        full_text = "\n\n".join(text_parts)

    except Exception as e:
        err_console.print(f"[red]Error:[/red] Failed to read PDF: {e}")
        raise typer.Exit(1)

    # Save to working directory
    work_dir = db.get_working_dir()
    output_filename = pdf_path.stem + ".txt"
    output_path = work_dir / output_filename

    output_path.write_text(full_text)

    console.print(f"[green]Extracted text from[/green] [cyan]{pdf_path.name}[/cyan]")
    console.print(f"[green]Saved to:[/green] [cyan]{output_path}[/cyan]")
    console.print(f"[dim]{len(reader.pages)} pages, {len(full_text)} characters[/dim]")


def _detect_account_from_path(pdf_path: Path) -> db.Account | None:
    """Auto-detect which account a PDF belongs to by checking if it's inside a configured inbox."""
    resolved = str(pdf_path.resolve())
    for account in db.get_local_accounts():
        for inbox in db.get_account_inboxes(account.id):
            if resolved.startswith(inbox):
                return account
    return None


@statements_app.command("parse")
def statements_parse(
    pdf_path: Annotated[Path, typer.Argument(help="Path to PDF statement")],
    save_json: Annotated[bool, typer.Option("--json", "-j", help="Save parsed data as JSON")] = False,
    save: Annotated[bool, typer.Option("--save", "-s", help="Save parsed data to the local database")] = False,
    account: Annotated[
        str | None, typer.Option("--account", "-a", help="Account name (fuzzy match) for --save")
    ] = None,
    parser: Annotated[str, typer.Option("--parser", help="Parser to use: claude or openai")] = "claude",
) -> None:
    """Parse a PDF statement to extract balances and transactions."""
    import json

    if not pdf_path.exists():
        err_console.print(f"[red]Error:[/red] File '{pdf_path}' does not exist")
        raise typer.Exit(1)

    if not pdf_path.suffix.lower() == ".pdf":
        err_console.print(f"[red]Error:[/red] File '{pdf_path}' is not a PDF")
        raise typer.Exit(1)

    if parser == "openai":
        from ynab_helper.statement_parser import parse_statement_openai

        with console.status(f"[dim]Parsing with OpenAI ({pdf_path.name})... this may take 1-2 min[/dim]"):
            try:
                data = parse_statement_openai(pdf_path.resolve())
            except Exception as e:
                err_console.print(f"[red]Error:[/red] Failed to parse statement: {e}")
                raise typer.Exit(1)
    else:
        from pypdf import PdfReader

        from ynab_helper.statement_parser import parse_statement

        # Read PDF and extract text
        console.print("[dim]Reading PDF...[/dim]")
        try:
            reader = PdfReader(pdf_path)
            text_parts = []
            for page in reader.pages:
                page_text = page.extract_text()
                if page_text:
                    text_parts.append(page_text)

            if not text_parts:
                err_console.print("[red]Error:[/red] No text could be extracted from the PDF")
                raise typer.Exit(1)

            full_text = "\n\n".join(text_parts)

        except Exception as e:
            err_console.print(f"[red]Error:[/red] Failed to read PDF: {e}")
            raise typer.Exit(1)

        console.print("[dim]Parsing statement with Claude...[/dim]")
        try:
            data = parse_statement(full_text)
        except FileNotFoundError:
            err_console.print(
                "[red]Error:[/red] Claude CLI not found. Install with: npm install -g @anthropic-ai/claude-code"
            )
            raise typer.Exit(1)
        except Exception as e:
            err_console.print(f"[red]Error:[/red] Failed to parse statement: {e}")
            raise typer.Exit(1)

    # Display results
    console.print()
    console.print("[bold]Statement Summary[/bold]")
    console.print("─" * 40)

    if data.account_name:
        console.print(f"Account: [cyan]{data.account_name}[/cyan]", end="")
        if data.account_number_last4:
            console.print(f" [dim](...{data.account_number_last4})[/dim]")
        else:
            console.print()

    if data.start_date or data.end_date:
        period = f"{data.start_date or '?'} to {data.end_date or '?'}"
        console.print(f"Statement Period: [cyan]{period}[/cyan]")

    console.print()
    if data.starting_balance is not None:
        console.print(f"Starting Balance: {format_currency(data.starting_balance)}")
    if data.ending_balance is not None:
        console.print(f"Ending Balance:   {format_currency(data.ending_balance)}")

    # Transactions table
    if data.transactions:
        console.print()
        table = Table(title=f"Transactions ({len(data.transactions)})")
        table.add_column("Date", style="dim")
        table.add_column("Description", style="cyan", max_width=50)
        table.add_column("Amount", justify="right")

        total = 0.0
        for txn in data.transactions:
            table.add_row(txn.date, txn.description, format_currency(txn.amount))
            total += txn.amount

        console.print(table)
        console.print(f"[dim]Net change: {format_currency(total)}[/dim]")
    else:
        console.print("\n[yellow]No transactions found.[/yellow]")

    # Save JSON if requested
    if save_json:
        work_dir = db.get_working_dir()
        json_path = work_dir / (pdf_path.stem + ".json")
        json_path.write_text(data.model_dump_json(indent=2))
        console.print(f"\n[green]Saved JSON to:[/green] [cyan]{json_path}[/cyan]")

    # Save to database if requested
    if save:
        # Resolve account: explicit flag, or auto-detect from inbox paths
        matched_account: db.Account | None = None
        if account:
            local_accounts = db.get_local_accounts()
            account_objs = [type("A", (), {"id": a.id, "name": a.name}) for a in local_accounts]
            matched = fuzzy_find_account(account_objs, account)  # type: ignore[arg-type]
            if matched:
                matched_account = db.get_account_by_id(matched.id)
            if not matched_account:
                err_console.print(f"[red]Error:[/red] No account matching '{account}'")
                raise typer.Exit(1)
        else:
            matched_account = _detect_account_from_path(pdf_path)
            if matched_account:
                console.print(f"\n[dim]Auto-detected account:[/dim] [cyan]{matched_account.name}[/cyan]")
            else:
                err_console.print("[red]Error:[/red] Could not auto-detect account from path")
                err_console.print("Use --account to specify manually")
                raise typer.Exit(1)

        transactions_json = json.dumps([t.model_dump() for t in data.transactions])
        db.save_statement(
            account_id=matched_account.id,
            pdf_path=str(pdf_path.resolve()),
            start_date=data.start_date,
            end_date=data.end_date,
            starting_balance=data.starting_balance,
            ending_balance=data.ending_balance,
            transactions_json=transactions_json,
            parsed_at=datetime.now().isoformat(),
        )
        console.print(f"\n[green]Saved to database:[/green] {matched_account.name} ({len(data.transactions)} txns)")


@statements_app.command("balances")
def statements_balances(
    directory: Annotated[Path, typer.Argument(help="Directory to search for PDF statements")],
    parse: Annotated[bool, typer.Option("--parse", "-p", help="Parse uncached PDFs")] = False,
    force: Annotated[bool, typer.Option("--force", "-f", help="Re-parse already cached statements")] = False,
    budget: Annotated[
        str | None, typer.Option("--budget", "-b", help="Budget name or ID (for account matching)")
    ] = None,
    workers: Annotated[int, typer.Option("--workers", "-w", help="Number of parallel workers for parsing")] = 5,
    parser: Annotated[str, typer.Option("--parser", help="Parser to use: claude or openai")] = "claude",
) -> None:
    """List starting and ending balances for all PDF statements in a directory."""
    import json
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from ynab_helper.statement_parser import StatementData

    use_openai = parser == "openai"

    if not directory.exists():
        err_console.print(f"[red]Error:[/red] Directory '{directory}' does not exist")
        raise typer.Exit(1)

    if not directory.is_dir():
        err_console.print(f"[red]Error:[/red] '{directory}' is not a directory")
        raise typer.Exit(1)

    # Find all PDFs recursively
    pdfs = sorted(directory.rglob("*.pdf"))

    if not pdfs:
        console.print("[yellow]No PDF files found.[/yellow]")
        return

    console.print(f"Found [cyan]{len(pdfs)}[/cyan] PDF files\n")

    # Get accounts for matching PDFs (needed for saving parsed results)
    accounts: list[Account] = []
    budget = get_budget_or_default(budget)
    if budget:
        try:
            with get_client() as client:
                budget_id = resolve_budget_id(client, budget)
                accounts = client.get_accounts(budget_id)
        except YNABError as e:
            err_console.print(f"[yellow]Warning:[/yellow] Could not fetch accounts: {e}")

    # Collect results: (pdf_path, start_date, end_date, starting_balance, ending_balance, total_payments, source)
    results: list[tuple[Path, str | None, str | None, float | None, float | None, float | None, str]] = []
    parsed_count = 0
    cached_count = 0
    skipped_count = 0
    saved_count = 0

    # Phase 1: Collect cached results and build work items for parsing
    @dataclass
    class _BalanceWorkItem:
        pdf: Path
        pdf_path_str: str
        full_text: str

    work_items: list[_BalanceWorkItem] = []

    for pdf in pdfs:
        pdf_path_str = str(pdf.resolve())

        # Check if already in database
        existing = db.get_statement_by_path(pdf_path_str)
        if existing and not force:
            # Calculate total credits (positive amounts = payments received/deposits)
            total_payments: float | None = None
            if existing.transactions_json:
                try:
                    transactions = json.loads(existing.transactions_json)
                    total_payments = sum(t.get("amount", 0) for t in transactions if t.get("amount", 0) > 0)
                except (json.JSONDecodeError, TypeError):
                    pass
            results.append(
                (
                    pdf,
                    existing.start_date,
                    existing.end_date,
                    existing.starting_balance,
                    existing.ending_balance,
                    total_payments,
                    "cached",
                )
            )
            cached_count += 1
            continue

        # Not in database (or force re-parse) - parse if requested
        if parse:
            if use_openai:
                work_items.append(_BalanceWorkItem(pdf, pdf_path_str, ""))
            else:
                from pypdf import PdfReader

                try:
                    reader = PdfReader(pdf)
                    text_parts = []
                    for page in reader.pages:
                        page_text = page.extract_text()
                        if page_text:
                            text_parts.append(page_text)

                    if not text_parts:
                        console.print(f"  [yellow]Warning: No text extracted:[/yellow] {pdf.name}")
                        results.append((pdf, None, None, None, None, None, "no text"))
                        skipped_count += 1
                        continue

                    full_text = "\n\n".join(text_parts)
                    work_items.append(_BalanceWorkItem(pdf, pdf_path_str, full_text))
                except Exception as e:
                    console.print(f"  [red]Error reading PDF:[/red] {pdf.name}: {e}")
                    results.append((pdf, None, None, None, None, None, "error"))
                    skipped_count += 1
        else:
            results.append((pdf, None, None, None, None, None, "not parsed"))
            skipped_count += 1

    # Phase 2: Parse work items in parallel
    if work_items:
        console.print(f"[cyan]Parsing {len(work_items)} statements with {workers} workers ({parser})...[/cyan]\n")

        def _parse_balance_item(
            item: _BalanceWorkItem,
        ) -> tuple[_BalanceWorkItem, StatementData | None, Exception | None]:
            """Parse a single statement in a worker thread."""
            try:
                if use_openai:
                    from ynab_helper.statement_parser import parse_statement_openai

                    data = parse_statement_openai(item.pdf)
                else:
                    from ynab_helper.statement_parser import parse_statement

                    data = parse_statement(item.full_text)
                return (item, data, None)
            except Exception as e:
                return (item, None, e)

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(_parse_balance_item, item): item for item in work_items}

            for future in as_completed(futures):
                item, data, error = future.result()

                if error or data is None:
                    console.print(f"  [red]Error:[/red] {item.pdf.name}: {error}")
                    results.append((item.pdf, None, None, None, None, None, "error"))
                    skipped_count += 1
                    continue

                # Calculate total credits
                total_payments = sum(t.amount for t in data.transactions if t.amount > 0) if data.transactions else None

                # Try to match PDF to an account and save to database
                matched_account = match_pdf_to_account(item.pdf, accounts) if accounts else None
                if matched_account:
                    transactions_json = json.dumps([t.model_dump() for t in data.transactions])
                    db.save_statement(
                        account_id=matched_account.id,
                        pdf_path=item.pdf_path_str,
                        start_date=data.start_date,
                        end_date=data.end_date,
                        starting_balance=data.starting_balance,
                        ending_balance=data.ending_balance,
                        transactions_json=transactions_json,
                        parsed_at=datetime.now().isoformat(),
                    )
                    saved_count += 1
                    console.print(f"  [green]✓ Saved[/green] {item.pdf.name} → {matched_account.name}")

                results.append(
                    (
                        item.pdf,
                        data.start_date,
                        data.end_date,
                        data.starting_balance,
                        data.ending_balance,
                        total_payments,
                        "parsed",
                    )
                )
                parsed_count += 1

    # Sort results by end_date (most recent first), then by filename
    def sort_key(r: tuple) -> tuple:
        pdf_path, start_date, end_date, _, _, _, _ = r
        # Sort by end_date descending (None goes last), then by filename
        return (end_date or "0000-00-00", str(pdf_path.name))

    results.sort(key=sort_key, reverse=True)

    # Display results table
    table = Table(title=f"Statement Balances - {directory}")
    table.add_column("Month", style="cyan")
    table.add_column("Period", style="dim")
    table.add_column("Starting", justify="right")
    table.add_column("Ending", justify="right")
    table.add_column("Credits", justify="right")
    table.add_column("Source", style="dim")

    for pdf_path, start_date, end_date, starting_bal, ending_bal, total_pmts, source in results:
        # Format month from end_date
        if end_date:
            try:
                dt = datetime.strptime(end_date, "%Y-%m-%d")
                month_display = dt.strftime("%b %Y")
            except ValueError:
                month_display = end_date[:7] if len(end_date) >= 7 else end_date
        else:
            month_display = "[dim]—[/dim]"

        # Format period
        if start_date and end_date:
            period = f"{start_date} → {end_date}"
        elif end_date:
            period = f"→ {end_date}"
        elif start_date:
            period = f"{start_date} →"
        else:
            period = "[dim]—[/dim]"

        # Format balances
        if starting_bal is not None:
            start_display = format_currency(starting_bal)
        else:
            start_display = "[dim]—[/dim]"

        if ending_bal is not None:
            end_display = format_currency(ending_bal)
        else:
            end_display = "[dim]—[/dim]"

        if total_pmts is not None:
            total_display = format_currency(total_pmts)
        else:
            total_display = "[dim]—[/dim]"

        # Source styling
        if source == "cached":
            source_display = "[green]cached[/green]"
        elif source == "parsed":
            source_display = "[cyan]parsed[/cyan]"
        elif source == "not parsed":
            source_display = "[yellow]not parsed[/yellow]"
        else:
            source_display = f"[red]{source}[/red]"

        table.add_row(month_display, period, start_display, end_display, total_display, source_display)

    console.print(table)
    summary = f"Cached: {cached_count}  Parsed: {parsed_count}"
    if saved_count:
        summary += f"  [green]Saved: {saved_count}[/green]"
    summary += f"  Skipped: {skipped_count}"
    console.print(f"\n[dim]{summary}[/dim]")


@statements_app.command("status")
def statements_status(
    account: Annotated[str | None, typer.Option("--account", "-a", help="Filter by account name (fuzzy)")] = None,
    detail: Annotated[bool, typer.Option("--detail", "-d", help="Show every statement instead of summary")] = False,
) -> None:
    """Show parsed statement status per account."""

    statements = db.get_all_statements()
    if not statements:
        console.print("[yellow]No parsed statements in database.[/yellow]")
        console.print("Run: ynab statements process-all")
        return

    # Build account name lookup
    local_accounts = {a.id: a.name for a in db.get_local_accounts()}

    # Filter by account if specified
    if account:
        account_lower = account.lower()
        matching_ids = {aid for aid, name in local_accounts.items() if account_lower in name.lower()}
        if not matching_ids:
            from thefuzz import fuzz, process as fuzz_process

            names = list(local_accounts.values())
            result = fuzz_process.extractOne(account, names, scorer=fuzz.WRatio)
            if result and result[1] >= 60:
                matching_ids = {aid for aid, name in local_accounts.items() if name == result[0]}
                console.print(f"[dim]Matched account:[/dim] [cyan]{result[0]}[/cyan]\n")
            else:
                err_console.print(f"[red]Error:[/red] No account matching '{account}'")
                raise typer.Exit(1)
        statements = [s for s in statements if s.account_id in matching_ids]

    if not statements:
        console.print("[yellow]No statements found for filter.[/yellow]")
        return

    # Group by account
    by_account: dict[str, list[db.Statement]] = {}
    for stmt in statements:
        name = local_accounts.get(stmt.account_id, stmt.account_id[:12])
        by_account.setdefault(name, []).append(stmt)

    # Sort each group by end_date
    for stmts in by_account.values():
        stmts.sort(key=lambda s: s.end_date or "0000-00-00")

    if detail:
        _statements_status_detail(by_account)
    else:
        _statements_status_summary(by_account)


def _statements_status_summary(by_account: dict[str, list[db.Statement]]) -> None:
    """Show one row per account with coverage summary."""
    import json

    table = Table(title="Statement Status by Account")
    table.add_column("Account", style="cyan")
    table.add_column("Statements", justify="right")
    table.add_column("Earliest", style="dim")
    table.add_column("Latest")
    table.add_column("Total Txns", justify="right")
    table.add_column("Last Parsed", style="dim")

    total_statements = 0
    total_txns = 0

    for account_name in sorted(by_account):
        stmts = by_account[account_name]
        count = len(stmts)

        # Date range (already sorted by end_date)
        earliest = stmts[0].start_date or stmts[0].end_date or "—"
        latest_end = stmts[-1].end_date
        if latest_end:
            try:
                dt = datetime.strptime(latest_end, "%Y-%m-%d")
                latest_display = dt.strftime("%b %Y")
                # Color by staleness
                days_since = (datetime.now() - dt).days
                if days_since > 90:
                    latest_display = f"[red]{latest_display}[/red]"
                elif days_since > 45:
                    latest_display = f"[yellow]{latest_display}[/yellow]"
                else:
                    latest_display = f"[green]{latest_display}[/green]"
            except ValueError:
                latest_display = latest_end
        else:
            latest_display = "[dim]—[/dim]"

        # Format earliest
        if earliest and earliest != "—":
            try:
                dt = datetime.strptime(earliest, "%Y-%m-%d")
                earliest_display = dt.strftime("%b %Y")
            except ValueError:
                earliest_display = earliest
        else:
            earliest_display = "—"

        # Total transactions
        txn_count = 0
        for stmt in stmts:
            if stmt.transactions_json:
                try:
                    txn_count += len(json.loads(stmt.transactions_json))
                except (json.JSONDecodeError, TypeError):
                    pass

        # Most recent parsed_at
        last_parsed = max((s.parsed_at or "" for s in stmts), default="")
        last_parsed_display = last_parsed[:10] if last_parsed and len(last_parsed) >= 10 else last_parsed or "—"

        table.add_row(
            account_name,
            str(count),
            earliest_display,
            latest_display,
            str(txn_count),
            last_parsed_display,
        )
        total_statements += count
        total_txns += txn_count

    console.print(table)
    console.print(
        f"[dim]{total_statements} statement(s), {total_txns} transaction(s) "
        f"across {len(by_account)} account(s)[/dim]"
    )


def _statements_status_detail(by_account: dict[str, list[db.Statement]]) -> None:
    """Show every statement as a row."""
    import json

    table = Table(title="Parsed Statements")
    table.add_column("Account", style="cyan")
    table.add_column("Period", style="dim")
    table.add_column("Starting", justify="right")
    table.add_column("Ending", justify="right")
    table.add_column("Txns", justify="right")
    table.add_column("Parsed At", style="dim")
    table.add_column("PDF", style="dim", max_width=40)

    total_statements = 0
    total_txns = 0

    for account_name in sorted(by_account):
        for stmt in by_account[account_name]:
            # Period
            if stmt.start_date and stmt.end_date:
                try:
                    dt = datetime.strptime(stmt.end_date, "%Y-%m-%d")
                    period = dt.strftime("%b %Y")
                except ValueError:
                    period = f"{stmt.start_date} → {stmt.end_date}"
            elif stmt.end_date:
                period = stmt.end_date
            else:
                period = "—"

            # Transaction count
            txn_count = 0
            if stmt.transactions_json:
                try:
                    txn_count = len(json.loads(stmt.transactions_json))
                except (json.JSONDecodeError, TypeError):
                    pass

            # Parsed timestamp - just show date
            parsed_display = stmt.parsed_at[:10] if stmt.parsed_at and len(stmt.parsed_at) >= 10 else stmt.parsed_at

            # PDF filename only
            pdf_name = Path(stmt.pdf_path).name if stmt.pdf_path else "—"

            table.add_row(
                account_name,
                period,
                format_currency(stmt.starting_balance) if stmt.starting_balance is not None else "[dim]—[/dim]",
                format_currency(stmt.ending_balance) if stmt.ending_balance is not None else "[dim]—[/dim]",
                str(txn_count),
                parsed_display,
                pdf_name,
            )
            total_statements += 1
            total_txns += txn_count

    console.print(table)
    console.print(
        f"[dim]{total_statements} statement(s), {total_txns} transaction(s) "
        f"across {len(by_account)} account(s)[/dim]"
    )


@statements_app.command("find")
def statements_find(
    amount: Annotated[float, typer.Argument(help="Dollar amount to search for (e.g. 42.99 or -42.99)")],
    account: Annotated[str | None, typer.Option("--account", "-a", help="Filter by account name (fuzzy)")] = None,
    tolerance: Annotated[float, typer.Option("--tolerance", "-t", help="Match tolerance in dollars")] = 0.01,
    exact: Annotated[
        bool, typer.Option("--exact", "-e", help="Match exact sign (negative=debit, positive=credit)")
    ] = False,
) -> None:
    """Find transactions in parsed statements by dollar amount."""
    import json

    statements = db.get_all_statements()
    if not statements:
        console.print("[yellow]No parsed statements found.[/yellow]")
        console.print("Run: ynab statements process-all")
        return

    # Build account name lookup
    local_accounts = {a.id: a.name for a in db.get_local_accounts()}

    # Filter by account if specified
    if account:
        account_lower = account.lower()
        matching_ids = {aid for aid, name in local_accounts.items() if account_lower in name.lower()}
        if not matching_ids:
            # Try fuzzy match
            from thefuzz import fuzz, process as fuzz_process

            names = list(local_accounts.values())
            result = fuzz_process.extractOne(account, names, scorer=fuzz.WRatio)
            if result and result[1] >= 60:
                matching_ids = {aid for aid, name in local_accounts.items() if name == result[0]}
                console.print(f"[dim]Matched account:[/dim] [cyan]{result[0]}[/cyan]\n")
            else:
                err_console.print(f"[red]Error:[/red] No account matching '{account}'")
                raise typer.Exit(1)
        statements = [s for s in statements if s.account_id in matching_ids]

    # Search transactions
    hits: list[tuple[str, str | None, str, str, float]] = []  # (account_name, period, date, description, amount)
    for stmt in statements:
        if not stmt.transactions_json:
            continue
        try:
            transactions = json.loads(stmt.transactions_json)
        except (json.JSONDecodeError, TypeError):
            continue

        account_name = local_accounts.get(stmt.account_id, stmt.account_id[:12])
        period = stmt.end_date

        for txn in transactions:
            txn_amount = txn.get("amount", 0)
            if exact:
                match = abs(txn_amount - amount) <= tolerance
            else:
                match = abs(abs(txn_amount) - abs(amount)) <= tolerance
            if match:
                hits.append(
                    (
                        account_name,
                        period,
                        txn.get("date", "?"),
                        txn.get("description", ""),
                        txn_amount,
                    )
                )

    if not hits:
        console.print(f"[yellow]No transactions found matching ${amount:.2f}[/yellow]")
        return

    # Sort by date descending
    hits.sort(key=lambda h: h[2], reverse=True)

    sign_note = " (exact sign)" if exact else ""
    table = Table(title=f"Transactions matching ${amount:.2f}{sign_note}")
    table.add_column("Date", style="dim")
    table.add_column("Account", style="cyan")
    table.add_column("Statement", style="dim")
    table.add_column("Description", max_width=50)
    table.add_column("Amount", justify="right")

    for account_name, period, txn_date, description, txn_amount in hits:
        # Format statement period as month
        if period:
            try:
                dt = datetime.strptime(period, "%Y-%m-%d")
                period_display = dt.strftime("%b %Y")
            except ValueError:
                period_display = period
        else:
            period_display = "—"

        table.add_row(txn_date, account_name, period_display, description, format_currency(txn_amount))

    console.print(table)
    console.print(f"[dim]Found {len(hits)} matching transaction(s)[/dim]")


@statements_app.command("process-all")
def statements_process_all(
    force: Annotated[bool, typer.Option("--force", "-f", help="Re-process already parsed statements")] = False,
    workers: Annotated[int, typer.Option("--workers", "-w", help="Number of parallel workers for parsing")] = 5,
    parser: Annotated[str, typer.Option("--parser", help="Parser to use: claude or openai")] = "claude",
) -> None:
    """Process all PDF statements for accounts with configured inboxes."""
    import json
    from concurrent.futures import ThreadPoolExecutor, as_completed

    from ynab_helper.statement_parser import StatementData

    use_openai = parser == "openai"

    # Get accounts with statement inboxes
    all_accounts = db.get_local_accounts()
    accounts_with_inbox = [(a, db.get_account_inboxes(a.id)) for a in all_accounts]
    accounts_with_inbox = [(a, inboxes) for a, inboxes in accounts_with_inbox if inboxes]

    if not accounts_with_inbox:
        console.print("[yellow]No accounts have statement inboxes configured.[/yellow]")
        console.print("Run: ynab local auto-match <path>")
        return

    console.print(f"Found [cyan]{len(accounts_with_inbox)}[/cyan] accounts with statement inboxes")
    console.print(f"[dim]Parser: {parser}[/dim]\n")

    total_skipped = 0

    # Phase 1: Collect work items
    @dataclass
    class _WorkItem:
        account: db.Account
        pdf_path: Path
        pdf_path_str: str
        full_text: str  # Only used for claude parser; empty string for openai

    work_items: list[_WorkItem] = []
    no_text_count = 0

    for account, inboxes in accounts_with_inbox:
        for inbox_dir in inboxes:
            inbox_path = Path(inbox_dir)
            if not inbox_path.exists():
                console.print(f"[yellow]Warning:[/yellow] Inbox not found for {account.name}: {inbox_path}")
                continue

            # Find all PDFs in inbox
            pdfs = sorted(inbox_path.rglob("*.pdf"))
            if not pdfs:
                continue

            console.print(f"[bold]{account.name}[/bold] ({inbox_path}) - {len(pdfs)} PDFs")

            for pdf_path in pdfs:
                pdf_path_str = str(pdf_path.resolve())

                # Check if already processed
                existing = db.get_statement_by_path(pdf_path_str)
                if existing and not force:
                    console.print(f"  [dim]Skipping (already parsed):[/dim] {pdf_path.name}")
                    total_skipped += 1
                    continue

                if use_openai:
                    # OpenAI parser sends the PDF directly — no text extraction needed
                    work_items.append(_WorkItem(account, pdf_path, pdf_path_str, ""))
                else:
                    # Claude parser needs extracted text
                    from pypdf import PdfReader

                    try:
                        reader = PdfReader(pdf_path)
                        text_parts = []
                        for page in reader.pages:
                            page_text = page.extract_text()
                            if page_text:
                                text_parts.append(page_text)

                        if not text_parts:
                            console.print(f"  [yellow]Warning: No text extracted:[/yellow] {pdf_path.name}")
                            no_text_count += 1
                            continue

                        full_text = "\n\n".join(text_parts)
                        work_items.append(_WorkItem(account, pdf_path, pdf_path_str, full_text))
                    except Exception as e:
                        console.print(f"  [red]Error reading PDF:[/red] {pdf_path.name}: {e}")
                        no_text_count += 1

    if not work_items:
        console.print(f"\n[dim]Nothing to parse. Skipped: {total_skipped}[/dim]")
        return

    console.print(f"\n[cyan]Parsing {len(work_items)} statements with {workers} workers...[/cyan]\n")

    # Phase 2: Parse in parallel using ThreadPoolExecutor
    total_processed = 0
    total_errors = 0

    def _parse_work_item(
        item: _WorkItem,
    ) -> tuple[_WorkItem, StatementData | None, Exception | None]:
        """Parse a single statement in a worker thread."""
        try:
            if use_openai:
                from ynab_helper.statement_parser import parse_statement_openai

                data = parse_statement_openai(item.pdf_path)
            else:
                from ynab_helper.statement_parser import parse_statement

                data = parse_statement(item.full_text)
            return (item, data, None)
        except Exception as e:
            return (item, None, e)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = {executor.submit(_parse_work_item, item): item for item in work_items}

        for future in as_completed(futures):
            item, data, error = future.result()

            if error or data is None:
                console.print(f"  [red]Error:[/red] {item.pdf_path.name}: {error}")
                total_errors += 1
                continue

            # Save to database in main thread
            try:
                transactions_json = json.dumps([t.model_dump() for t in data.transactions])
                db.save_statement(
                    account_id=item.account.id,
                    pdf_path=item.pdf_path_str,
                    start_date=data.start_date,
                    end_date=data.end_date,
                    starting_balance=data.starting_balance,
                    ending_balance=data.ending_balance,
                    transactions_json=transactions_json,
                    parsed_at=datetime.now().isoformat(),
                )

                txn_count = len(data.transactions)
                period = ""
                if data.start_date or data.end_date:
                    period = f" ({data.start_date or '?'} to {data.end_date or '?'})"
                console.print(f"  [green]✓[/green] {item.pdf_path.name} - {txn_count} transactions{period}")
                total_processed += 1
            except Exception as e:
                console.print(f"  [red]Error saving:[/red] {item.pdf_path.name}: {e}")
                total_errors += 1

    console.print()
    console.print(f"[green]Processed: {total_processed}[/green]  ", end="")
    console.print(f"[dim]Skipped: {total_skipped}[/dim]  ", end="")
    if total_errors or no_text_count:
        console.print(f"[red]Errors: {total_errors + no_text_count}[/red]")
    else:
        console.print()


@dataclass
class _MatchCandidate:
    """A candidate match between a statement transaction and a YNAB transaction."""

    stmt_idx: int
    ynab_idx: int
    amount_diff: float
    date_diff: int  # days
    name_score: int  # 0-100 fuzzy score
    combined_score: float  # higher is better


def _match_transactions(
    stmt_txns: list[dict],
    ynab_txns: list[Transaction],
    amount_tolerance: float = 0.01,
    date_tolerance: int = 5,
) -> tuple[list[tuple[dict, Transaction]], list[dict], list[Transaction]]:
    """Match statement transactions against YNAB transactions using greedy scored matching.

    Amounts are compared with sign — $20.65 and $-20.65 will NOT match.

    Returns (matched_pairs, unmatched_stmt, unmatched_ynab).
    """
    # Build all candidate pairs
    candidates: list[_MatchCandidate] = []

    for si, stmt in enumerate(stmt_txns):
        stmt_amount = stmt.get("amount", 0.0)
        stmt_date_str = stmt.get("date", "")
        stmt_desc = stmt.get("description", "")

        try:
            stmt_date = date.fromisoformat(stmt_date_str)
        except (ValueError, TypeError):
            stmt_date = None

        for yi, ynab in enumerate(ynab_txns):
            amount_diff = abs(stmt_amount - ynab.amount_dollars)
            if amount_diff > amount_tolerance:
                continue

            # Date check
            try:
                ynab_date = date.fromisoformat(ynab.date)
            except (ValueError, TypeError):
                continue

            if stmt_date is None:
                continue

            date_diff = abs((stmt_date - ynab_date).days)
            if date_diff > date_tolerance:
                continue

            # Name similarity
            name_score = fuzz.token_sort_ratio(stmt_desc, ynab.payee_name or "")

            # Combined score: prioritize exact amounts, then close dates, then name match
            # Higher is better
            combined = (100 - amount_diff * 1000) + (100 - date_diff * 20) + name_score

            candidates.append(
                _MatchCandidate(
                    stmt_idx=si,
                    ynab_idx=yi,
                    amount_diff=amount_diff,
                    date_diff=date_diff,
                    name_score=name_score,
                    combined_score=combined,
                )
            )

    # Greedy assignment: best score first, each transaction matched at most once
    candidates.sort(key=lambda c: c.combined_score, reverse=True)
    used_stmt: set[int] = set()
    used_ynab: set[int] = set()
    matched_pairs: list[tuple[dict, Transaction]] = []

    for c in candidates:
        if c.stmt_idx in used_stmt or c.ynab_idx in used_ynab:
            continue
        matched_pairs.append((stmt_txns[c.stmt_idx], ynab_txns[c.ynab_idx]))
        used_stmt.add(c.stmt_idx)
        used_ynab.add(c.ynab_idx)

    unmatched_stmt = [t for i, t in enumerate(stmt_txns) if i not in used_stmt]
    unmatched_ynab = [t for i, t in enumerate(ynab_txns) if i not in used_ynab]

    return matched_pairs, unmatched_stmt, unmatched_ynab


@statements_app.command("compare")
def statements_compare(
    account: Annotated[str, typer.Argument(help="Account name (fuzzy matched)")],
    month: Annotated[str, typer.Option("--month", "-m", help="Month to compare (YYYY-MM)")],
    budget: Annotated[str | None, typer.Option("--budget", "-b", help="Budget name or ID")] = None,
    amount_tolerance: Annotated[
        float, typer.Option("--amount-tolerance", help="Amount match tolerance in dollars")
    ] = 0.01,
    date_tolerance: Annotated[int, typer.Option("--date-tolerance", help="Date match tolerance in days")] = 5,
    push: Annotated[bool, typer.Option("--push", help="Push missing transactions to YNAB")] = False,
) -> None:
    """Compare YNAB transactions against parsed statement transactions for a month."""
    import json

    # Parse month
    try:
        year, mon = month.split("-")
        year_int, mon_int = int(year), int(mon)
        month_start = date(year_int, mon_int, 1)
        if mon_int == 12:
            month_end = date(year_int + 1, 1, 1) - timedelta(days=1)
        else:
            month_end = date(year_int, mon_int + 1, 1) - timedelta(days=1)
    except (ValueError, IndexError):
        err_console.print("[red]Error:[/red] Month must be in YYYY-MM format")
        raise typer.Exit(1)

    # Resolve account from local DB
    local_accounts = db.get_local_accounts()
    if not local_accounts:
        err_console.print("[red]Error:[/red] No accounts synced yet. Run: ynab local sync")
        raise typer.Exit(1)

    # Fuzzy match account name against local accounts
    account_names = [a.name for a in local_accounts]
    result = process.extractOne(account, account_names, scorer=fuzz.WRatio)
    matched_local: db.Account | None = None
    if result and result[1] >= 60:
        for a in local_accounts:
            if a.name == result[0]:
                matched_local = a
                break

    if not matched_local:
        err_console.print(f"[red]Error:[/red] No account matching '{account}'")
        console.print("\n[dim]Available accounts:[/dim]")
        for a in local_accounts:
            console.print(f"  [cyan]{a.name}[/cyan]")
        raise typer.Exit(1)

    if matched_local.name.lower() != account.lower():
        console.print(f"[dim]Matched account:[/dim] [cyan]{matched_local.name}[/cyan]")

    # Load statement transactions from DB
    statements = db.get_statements_for_account(matched_local.id)
    if not statements:
        err_console.print(f"[red]Error:[/red] No parsed statements found for {matched_local.name}")
        err_console.print("Run: ynab statements process-all")
        raise typer.Exit(1)

    # Find the statement whose end_date falls in the target month.
    # This ensures we use the statement's actual billing period (e.g. Oct 28 - Nov 27)
    # rather than the calendar month, which would cause mismatches at the edges.
    target_stmt: db.Statement | None = None
    for stmt in statements:
        try:
            stmt_end = date.fromisoformat(stmt.end_date) if stmt.end_date else None
        except ValueError:
            continue
        if stmt_end and month_start <= stmt_end <= month_end:
            target_stmt = stmt
            break

    if not target_stmt:
        err_console.print(f"[red]Error:[/red] No statement with end_date in {month} for {matched_local.name}")
        err_console.print("[dim]Available statement periods:[/dim]")
        for stmt in sorted(statements, key=lambda s: s.end_date or ""):
            if stmt.start_date and stmt.end_date:
                console.print(f"  [dim]{stmt.start_date} → {stmt.end_date}[/dim]")
        raise typer.Exit(1)

    # Use the statement's actual date range for both sides
    try:
        period_start = date.fromisoformat(target_stmt.start_date) if target_stmt.start_date else month_start
        period_end = date.fromisoformat(target_stmt.end_date) if target_stmt.end_date else month_end
    except ValueError:
        period_start = month_start
        period_end = month_end

    console.print(f"[dim]Using statement period: {period_start} → {period_end}[/dim]")

    # Collect all transactions from the statement
    stmt_txns: list[dict] = []
    if target_stmt.transactions_json:
        try:
            transactions = json.loads(target_stmt.transactions_json)
            stmt_txns = transactions
        except (json.JSONDecodeError, TypeError):
            pass

    console.print(f"[dim]Found {len(stmt_txns)} statement transaction(s)[/dim]")

    # Fetch YNAB transactions for the statement's actual period
    budget_name = get_budget_or_default(budget)
    if not budget_name:
        err_console.print("[red]Error:[/red] No budget specified and no default set")
        raise typer.Exit(1)

    try:
        with get_client() as client:
            budget_id = resolve_budget_id(client, budget_name)
            ynab_account_id = matched_local.id

            ynab_txns = client.get_transactions(budget_id, ynab_account_id, since_date=str(period_start))
            # Filter to statement period end
            ynab_txns = [t for t in ynab_txns if t.date <= str(period_end)]
    except YNABError as e:
        err_console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(1)

    console.print(f"[dim]Found {len(ynab_txns)} YNAB transaction(s) for period[/dim]\n")

    # Run matching
    matched_pairs, unmatched_stmt, unmatched_ynab = _match_transactions(
        stmt_txns,
        ynab_txns,
        amount_tolerance=amount_tolerance,
        date_tolerance=date_tolerance,
    )

    # Summary
    summary_table = Table(title=f"Comparison Summary — {matched_local.name} — {month}", show_header=False)
    summary_table.add_column("Metric", style="bold")
    summary_table.add_column("Count", justify="right")
    summary_table.add_row("Matched", f"[green]{len(matched_pairs)}[/green]")
    summary_table.add_row(
        "Missing from YNAB", f"[red]{len(unmatched_stmt)}[/red]" if unmatched_stmt else "[green]0[/green]"
    )
    summary_table.add_row(
        "Missing from Statement",
        f"[yellow]{len(unmatched_ynab)}[/yellow]" if unmatched_ynab else "[green]0[/green]",
    )
    console.print(summary_table)

    # Missing from YNAB (statement transactions with no match)
    if unmatched_stmt:
        console.print()
        missing_ynab_table = Table(title="Missing from YNAB (in statement, not in YNAB)")
        missing_ynab_table.add_column("Date", style="dim")
        missing_ynab_table.add_column("Description", style="cyan", max_width=50)
        missing_ynab_table.add_column("Amount", justify="right")

        unmatched_stmt.sort(key=lambda t: t.get("date", ""))
        for txn in unmatched_stmt:
            missing_ynab_table.add_row(
                txn.get("date", "?"),
                txn.get("description", ""),
                format_currency(txn.get("amount", 0)),
            )
        console.print(missing_ynab_table)

    # Missing from Statement (YNAB transactions with no match)
    if unmatched_ynab:
        console.print()
        missing_stmt_table = Table(title="Missing from Statement (in YNAB, not in statement)")
        missing_stmt_table.add_column("Date", style="dim")
        missing_stmt_table.add_column("Payee", style="cyan", max_width=50)
        missing_stmt_table.add_column("Amount", justify="right")
        missing_stmt_table.add_column("Status", justify="center")

        unmatched_ynab.sort(key=lambda t: t.date)
        for ynab_txn in unmatched_ynab:
            status = ""
            if ynab_txn.cleared == "reconciled":
                status = "[green]R[/green]"
            elif ynab_txn.cleared == "cleared":
                status = "[blue]C[/blue]"
            else:
                status = "[yellow]U[/yellow]"

            missing_stmt_table.add_row(
                ynab_txn.date,
                ynab_txn.payee_name or "[dim]—[/dim]",
                format_currency(ynab_txn.amount_dollars),
                status,
            )
        console.print(missing_stmt_table)

    if not unmatched_stmt and not unmatched_ynab:
        console.print("\n[green]All transactions matched![/green]")

    # Push missing transactions to YNAB
    if push:
        if not unmatched_stmt:
            console.print("\n[dim]Nothing to push — no missing transactions.[/dim]")
        else:
            console.print(f"\n[bold]Push {len(unmatched_stmt)} transaction(s) to YNAB?[/bold]")
            for txn in unmatched_stmt:
                console.print(
                    f"  {txn.get('date', '?')}  {txn.get('description', '')[:60]:<60s}  "
                    f"{format_currency(txn.get('amount', 0))}"
                )

            if not typer.confirm("\nProceed?", default=False):
                console.print("[dim]Aborted.[/dim]")
                raise typer.Exit(0)

            # Build YNAB transaction payloads
            # Group by (amount_milliunits, date) for import_id occurrence numbering
            # Use a timestamp suffix to avoid YNAB's import_id dedup rejecting
            # re-pushes of previously deleted transactions.
            from collections import Counter

            import secrets

            push_nonce = secrets.token_hex(2)  # 4 hex chars
            occurrence_counter: Counter[tuple[int, str]] = Counter()
            payloads: list[dict] = []

            for txn in unmatched_stmt:
                txn_date = txn.get("date", str(date.today()))
                txn_amount = txn.get("amount", 0.0)
                milliunits = int(round(txn_amount * 1000))
                description = txn.get("description", "")[:100]

                # Increment occurrence for this (amount, date) pair
                key = (milliunits, txn_date)
                occurrence_counter[key] += 1
                occurrence = occurrence_counter[key]

                # Max 36 chars. Nonce avoids YNAB rejecting re-pushes of deleted transactions.
                import_id = f"YH:{milliunits}:{txn_date}:{occurrence}:{push_nonce}"

                payloads.append(
                    {
                        "account_id": ynab_account_id,
                        "date": txn_date,
                        "amount": milliunits,
                        "payee_name": description,
                        "cleared": "uncleared",
                        "approved": False,
                        "memo": "Pushed from statement via ynab-helper",
                        "import_id": import_id,
                    }
                )

            # Send to YNAB
            try:
                with get_client() as push_client:
                    result = push_client.create_transactions(budget_id, payloads)

                created_ids = result.get("transaction_ids", [])
                duplicate_ids = result.get("duplicate_import_ids", [])

                result_table = Table(title="Push Results", show_header=False)
                result_table.add_column("Metric", style="bold")
                result_table.add_column("Count", justify="right")
                result_table.add_row("Created", f"[green]{len(created_ids)}[/green]")
                if duplicate_ids:
                    result_table.add_row("Skipped (duplicates)", f"[yellow]{len(duplicate_ids)}[/yellow]")
                console.print(result_table)
            except YNABError as e:
                err_console.print(f"[red]Error pushing transactions:[/red] {e}")
                raise typer.Exit(1)


@statements_app.command("check")
def statements_check(
    account: Annotated[str, typer.Argument(help="Account name (fuzzy matched)")],
    month: Annotated[str, typer.Option("--month", "-m", help="Month to check (YYYY-MM)")],
) -> None:
    """Check statement internal consistency (starting balance + debits - credits = ending balance)."""
    import json
    import logging

    logger = logging.getLogger(__name__)

    # Parse month
    try:
        year, mon = month.split("-")
        year_int, mon_int = int(year), int(mon)
        month_start = date(year_int, mon_int, 1)
        if mon_int == 12:
            month_end = date(year_int + 1, 1, 1) - timedelta(days=1)
        else:
            month_end = date(year_int, mon_int + 1, 1) - timedelta(days=1)
    except (ValueError, IndexError):
        err_console.print("[red]Error:[/red] Month must be in YYYY-MM format")
        raise typer.Exit(1)

    # Resolve account from local DB
    local_accounts = db.get_local_accounts()
    if not local_accounts:
        err_console.print("[red]Error:[/red] No accounts synced yet. Run: ynab local sync")
        raise typer.Exit(1)

    # Fuzzy match account name against local accounts
    account_names = [a.name for a in local_accounts]
    result = process.extractOne(account, account_names, scorer=fuzz.WRatio)
    matched_local: db.Account | None = None
    if result and result[1] >= 60:
        for a in local_accounts:
            if a.name == result[0]:
                matched_local = a
                break

    if not matched_local:
        err_console.print(f"[red]Error:[/red] No account matching '{account}'")
        console.print("\n[dim]Available accounts:[/dim]")
        for a in local_accounts:
            console.print(f"  [cyan]{a.name}[/cyan]")
        raise typer.Exit(1)

    if matched_local.name.lower() != account.lower():
        console.print(f"[dim]Matched account:[/dim] [cyan]{matched_local.name}[/cyan]")

    # Load statements from DB
    statements = db.get_statements_for_account(matched_local.id)
    if not statements:
        err_console.print(f"[red]Error:[/red] No parsed statements found for {matched_local.name}")
        err_console.print("Run: ynab statements process-all")
        raise typer.Exit(1)

    # Find the statement whose end_date falls in the target month
    target_stmt: db.Statement | None = None
    for stmt in statements:
        try:
            stmt_end = date.fromisoformat(stmt.end_date) if stmt.end_date else None
        except ValueError:
            continue
        if stmt_end and month_start <= stmt_end <= month_end:
            target_stmt = stmt
            break

    if not target_stmt:
        err_console.print(f"[red]Error:[/red] No statement with end_date in {month} for {matched_local.name}")
        err_console.print("[dim]Available statement periods:[/dim]")
        for stmt in sorted(statements, key=lambda s: s.end_date or ""):
            if stmt.start_date and stmt.end_date:
                console.print(f"  [dim]{stmt.start_date} → {stmt.end_date}[/dim]")
        raise typer.Exit(1)

    console.print(f"[dim]Statement period: {target_stmt.start_date} → {target_stmt.end_date}[/dim]")

    # Load transactions
    stmt_txns: list[dict] = []
    if target_stmt.transactions_json:
        try:
            stmt_txns = json.loads(target_stmt.transactions_json)
        except (json.JSONDecodeError, TypeError):
            err_console.print("[red]Error:[/red] Failed to parse statement transactions JSON")
            raise typer.Exit(1)

    starting_balance = target_stmt.starting_balance
    ending_balance = target_stmt.ending_balance

    if starting_balance is None or ending_balance is None:
        err_console.print("[red]Error:[/red] Statement is missing starting or ending balance")
        raise typer.Exit(1)

    # Compute debits and credits
    # In credit card statements: debits (charges) are negative amounts, credits (payments) are positive
    debits = [txn for txn in stmt_txns if txn.get("amount", 0) < 0]
    credits = [txn for txn in stmt_txns if txn.get("amount", 0) > 0]

    total_debits = sum(abs(txn["amount"]) for txn in debits)
    total_credits = sum(txn["amount"] for txn in credits)

    logger.debug("Starting balance: %.2f", starting_balance)
    logger.debug("Total debits (%d): %.2f", len(debits), total_debits)
    logger.debug("Total credits (%d): %.2f", len(credits), total_credits)

    # Credit card reconciliation: starting + debits - credits = ending
    computed_ending = starting_balance + total_debits - total_credits
    discrepancy = computed_ending - ending_balance

    logger.debug("Computed ending: %.2f", computed_ending)
    logger.debug("Actual ending: %.2f", ending_balance)
    logger.debug("Discrepancy: %.2f", discrepancy)

    # Display results
    table = Table(title=f"Statement Check: {matched_local.name} ({month})")
    table.add_column("Item", style="bold")
    table.add_column("Value", justify="right")

    table.add_row("Starting Balance", f"${starting_balance:,.2f}")
    table.add_row(f"Total Debits ({len(debits)} transactions)", f"${total_debits:,.2f}")
    table.add_row(f"Total Credits ({len(credits)} transactions)", f"${total_credits:,.2f}")
    table.add_row("", "")
    table.add_row("Computed Ending Balance", f"${computed_ending:,.2f}")
    table.add_row("Actual Ending Balance", f"${ending_balance:,.2f}")

    if abs(discrepancy) < 0.005:
        table.add_row("Discrepancy", f"[green]${discrepancy:,.2f}[/green]")
    else:
        table.add_row("Discrepancy", f"[red]${discrepancy:,.2f}[/red]")

    console.print(table)

    if abs(discrepancy) >= 0.005:
        console.print(
            "\n[yellow]Warning:[/yellow] Discrepancy detected. "
            "This may indicate a transaction was parsed with the wrong sign or amount."
        )
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
