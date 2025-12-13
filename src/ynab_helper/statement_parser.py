"""Parse bank statements using Claude Agent SDK."""

import asyncio
import json

from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query
from pydantic import BaseModel


class StatementTransaction(BaseModel):
    """A transaction from a bank statement."""

    date: str
    description: str
    amount: float  # Negative for debits/withdrawals, positive for credits/deposits


class StatementData(BaseModel):
    """Parsed data from a bank statement."""

    start_date: str | None = None
    end_date: str | None = None
    account_name: str | None = None
    account_number_last4: str | None = None
    starting_balance: float | None = None
    ending_balance: float | None = None
    transactions: list[StatementTransaction] = []


EXTRACTION_PROMPT = """\
You are a financial document parser. Extract structured data from the following bank/credit card statement text.

Extract:
1. Statement period start date (YYYY-MM-DD format)
2. Statement period end date (YYYY-MM-DD format)
3. Account name or type (if available)
4. Last 4 digits of account number (if available)
5. Starting/opening balance
6. Ending/closing balance
7. All transactions with date, description, and amount

For transaction amounts:
- Use NEGATIVE numbers for debits, withdrawals, purchases, fees, payments made
- Use POSITIVE numbers for credits, deposits, refunds, payments received

Return your response as a JSON object with this exact structure:
{
    "start_date": "YYYY-MM-DD or null",
    "end_date": "YYYY-MM-DD or null",
    "account_name": "string or null",
    "account_number_last4": "string or null",
    "starting_balance": number or null,
    "ending_balance": number or null,
    "transactions": [
        {"date": "YYYY-MM-DD", "description": "string", "amount": number},
        ...
    ]
}

Only return the JSON object, no other text.

STATEMENT TEXT:
"""


async def _parse_statement_async(text: str) -> StatementData:
    """Parse a bank statement using Claude Agent SDK (async)."""
    prompt = EXTRACTION_PROMPT + text

    options = ClaudeAgentOptions(
        max_turns=1,
    )

    response_text = ""
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, ResultMessage):
            response_text = message.result

    if not response_text:
        raise ValueError("No response from Claude")

    # Parse JSON from response
    # Handle potential markdown code blocks
    if response_text.startswith("```"):
        lines = response_text.split("\n")
        json_lines = []
        in_json = False
        for line in lines:
            if line.startswith("```") and not in_json:
                in_json = True
                continue
            elif line.startswith("```") and in_json:
                break
            elif in_json:
                json_lines.append(line)
        response_text = "\n".join(json_lines)

    data = json.loads(response_text)
    return StatementData(**data)


def parse_statement(text: str) -> StatementData:
    """Parse a bank statement using Claude Agent SDK."""
    return asyncio.run(_parse_statement_async(text))
