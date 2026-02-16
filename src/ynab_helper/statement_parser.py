"""Parse bank statements using Claude Agent SDK or OpenAI API."""

import asyncio
import base64
import json
import logging
from pathlib import Path

from pydantic import BaseModel

logger = logging.getLogger(__name__)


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
You are a financial document parser. Extract structured data from the following bank/credit card statement.

Extract:
1. Statement period start date (YYYY-MM-DD format)
2. Statement period end date (YYYY-MM-DD format)
3. Account name or type (if available)
4. Last 4 digits of account number (if available)
5. Starting/opening balance
6. Ending/closing balance
7. All transactions with date, description, and amount

For transaction amounts:
- Use NEGATIVE numbers for debits, withdrawals, purchases, fees, charges
- Use POSITIVE numbers for credits, deposits, refunds, payments received
- On credit card statements: purchases/charges are NEGATIVE, payments/autopay to the card are POSITIVE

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
"""


def _extract_json_from_response(response_text: str) -> dict:
    """Extract JSON from a response that may contain markdown code blocks."""
    text = response_text.strip()

    # Handle markdown code blocks
    if text.startswith("```"):
        lines = text.split("\n")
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
        text = "\n".join(json_lines)

    return json.loads(text)


# --- Claude Agent SDK parser (text-based) ---


async def _parse_statement_claude_async(text: str) -> StatementData:
    """Parse a bank statement using Claude Agent SDK (async)."""
    from claude_agent_sdk import ClaudeAgentOptions, ResultMessage, query

    prompt = EXTRACTION_PROMPT + "\nSTATEMENT TEXT:\n" + text

    options = ClaudeAgentOptions(
        max_turns=1,
    )

    response_text = ""
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, ResultMessage):
            response_text = message.result

    if not response_text:
        raise ValueError("No response from Claude")

    data = _extract_json_from_response(response_text)
    return StatementData(**data)


def parse_statement(text: str) -> StatementData:
    """Parse a bank statement using Claude Agent SDK (text input)."""
    return asyncio.run(_parse_statement_claude_async(text))


# --- OpenAI API parser (PDF-based) ---


def parse_statement_openai(pdf_path: Path, model: str = "gpt-5.2") -> StatementData:
    """Parse a bank statement by uploading the PDF directly to OpenAI's API.

    Args:
        pdf_path: Path to the PDF file.
        model: OpenAI model to use (must support vision/file inputs).

    Returns:
        Parsed statement data.
    """
    import os

    from openai import OpenAI

    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OPENAI_API_KEY not set in environment or .env file")

    client = OpenAI(api_key=api_key)

    # Read and base64-encode the PDF
    pdf_bytes = pdf_path.read_bytes()
    b64_content = base64.b64encode(pdf_bytes).decode("utf-8")
    file_data = f"data:application/pdf;base64,{b64_content}"

    logger.info("Sending PDF to OpenAI (%s, %.1f KB): %s", model, len(pdf_bytes) / 1024, pdf_path.name)

    response = client.chat.completions.create(
        model=model,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "file",
                        "file": {
                            "filename": pdf_path.name,
                            "file_data": file_data,
                        },
                    },
                    {
                        "type": "text",
                        "text": EXTRACTION_PROMPT,
                    },
                ],
            }
        ],
        temperature=0,
    )

    response_text = response.choices[0].message.content
    if not response_text:
        raise ValueError("Empty response from OpenAI")

    logger.debug("OpenAI response for %s: %s", pdf_path.name, response_text[:200])

    data = _extract_json_from_response(response_text)
    return StatementData(**data)
