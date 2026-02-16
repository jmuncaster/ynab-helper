"""YNAB API client implementation."""

from dataclasses import dataclass
from typing import Any

import httpx


class YNABError(Exception):
    """Base exception for YNAB API errors."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class Budget:
    """Represents a YNAB budget."""

    id: str
    name: str

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Budget":
        return cls(id=data["id"], name=data["name"])


@dataclass
class Account:
    """Represents a YNAB account."""

    id: str
    name: str
    type: str
    on_budget: bool
    closed: bool
    balance: int  # In milliunits (divide by 1000 for dollars)
    cleared_balance: int
    uncleared_balance: int
    last_reconciled_at: str | None  # ISO 8601 timestamp

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Account":
        return cls(
            id=data["id"],
            name=data["name"],
            type=data["type"],
            on_budget=data["on_budget"],
            closed=data["closed"],
            balance=data["balance"],
            cleared_balance=data["cleared_balance"],
            uncleared_balance=data["uncleared_balance"],
            last_reconciled_at=data.get("last_reconciled_at"),
        )

    @property
    def balance_dollars(self) -> float:
        return self.balance / 1000

    @property
    def cleared_balance_dollars(self) -> float:
        return self.cleared_balance / 1000

    @property
    def uncleared_balance_dollars(self) -> float:
        return self.uncleared_balance / 1000


@dataclass
class Transaction:
    """Represents a YNAB transaction."""

    id: str
    date: str
    amount: int  # In milliunits
    memo: str | None
    cleared: str  # "cleared", "uncleared", or "reconciled"
    approved: bool
    payee_id: str | None
    payee_name: str | None
    category_name: str | None
    account_id: str
    account_name: str
    deleted: bool

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> "Transaction":
        return cls(
            id=data["id"],
            date=data["date"],
            amount=data["amount"],
            memo=data.get("memo"),
            cleared=data["cleared"],
            approved=data["approved"],
            payee_id=data.get("payee_id"),
            payee_name=data.get("payee_name"),
            category_name=data.get("category_name"),
            account_id=data["account_id"],
            account_name=data.get("account_name", ""),
            deleted=data.get("deleted", False),
        )

    @property
    def amount_dollars(self) -> float:
        return self.amount / 1000


class YNABClient:
    """Client for interacting with the YNAB API."""

    BASE_URL = "https://api.ynab.com/v1"

    def __init__(self, api_token: str) -> None:
        """Initialize the YNAB client with an API token."""
        self.api_token = api_token
        self._client = httpx.Client(
            base_url=self.BASE_URL,
            headers={"Authorization": f"Bearer {api_token}"},
        )

    def close(self) -> None:
        """Close the HTTP client."""
        self._client.close()

    def __enter__(self) -> "YNABClient":
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        """Make an API request and return the response data."""
        response = self._client.request(method, path, **kwargs)
        if response.status_code >= 400:
            try:
                error_data = response.json()
                error_detail = error_data.get("error", {}).get("detail", response.text)
            except Exception:
                error_detail = response.text
            raise YNABError(f"API error: {error_detail}", status_code=response.status_code)
        return response.json()

    def get_budgets(self) -> list[Budget]:
        """Get all budgets for the authenticated user."""
        data = self._request("GET", "/budgets")
        return [Budget.from_api(b) for b in data["data"]["budgets"]]

    def get_budget_by_name(self, name: str) -> Budget | None:
        """Get a budget by name (case-insensitive)."""
        budgets = self.get_budgets()
        name_lower = name.lower()
        for budget in budgets:
            if budget.name.lower() == name_lower:
                return budget
        return None

    def get_accounts(self, budget_id: str) -> list[Account]:
        """Get all accounts for a budget."""
        data = self._request("GET", f"/budgets/{budget_id}/accounts")
        return [Account.from_api(a) for a in data["data"]["accounts"]]

    def get_account(self, budget_id: str, account_id: str) -> Account | None:
        """Get a single account by ID."""
        try:
            data = self._request("GET", f"/budgets/{budget_id}/accounts/{account_id}")
            return Account.from_api(data["data"]["account"])
        except YNABError:
            return None

    def get_account_by_name(self, budget_id: str, name: str) -> Account | None:
        """Get an account by name (case-insensitive)."""
        accounts = self.get_accounts(budget_id)
        name_lower = name.lower()
        for account in accounts:
            if account.name.lower() == name_lower:
                return account
        return None

    def get_transactions(
        self,
        budget_id: str,
        account_id: str | None = None,
        since_date: str | None = None,
    ) -> list[Transaction]:
        """Get transactions for a budget, optionally filtered by account."""
        if account_id:
            path = f"/budgets/{budget_id}/accounts/{account_id}/transactions"
        else:
            path = f"/budgets/{budget_id}/transactions"

        params = {}
        if since_date:
            params["since_date"] = since_date

        data = self._request("GET", path, params=params)
        return [Transaction.from_api(t) for t in data["data"]["transactions"] if not t.get("deleted", False)]

    def create_transactions(self, budget_id: str, transactions: list[dict[str, Any]]) -> dict[str, Any]:
        """Create one or more transactions in a budget.

        Each transaction dict should contain at minimum: account_id, date, amount (milliunits).
        Optional fields: payee_name, memo, cleared, approved, import_id.

        Returns API response data containing 'transaction_ids' and 'duplicate_import_ids'.
        """
        data = self._request("POST", f"/budgets/{budget_id}/transactions", json={"transactions": transactions})
        return data["data"]
