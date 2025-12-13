"""YNAB Helper CLI."""

from typing import Annotated

import typer
from environs import Env
from rich.console import Console
from rich.table import Table

from ynab_helper import db
from ynab_helper.client import YNABClient, YNABError

env = Env()
env.read_env()

console = Console()
err_console = Console(stderr=True)

app = typer.Typer(help="CLI tool to help reconcile YNAB accounts", no_args_is_help=True)
config_app = typer.Typer(help="Manage configuration and preferences")
app.add_typer(config_app, name="config")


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


if __name__ == "__main__":
    app()
