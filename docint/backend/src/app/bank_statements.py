"""Bank statement per-transaction schema, V18 running-balance rule, and PDF unlock (M10.4)."""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator
from pypdf import PdfReader, PdfWriter

from app.rules.registry import Issue


class BankTransaction(BaseModel):
    tx_date: date
    narration: str = Field(..., min_length=1)
    debit: Decimal = Decimal("0.00")
    credit: Decimal = Decimal("0.00")
    balance: Decimal

    @field_validator("debit", "credit")
    @classmethod
    def _non_negative(cls, v: Decimal) -> Decimal:
        if v < 0:
            raise ValueError("debit and credit must be non-negative")
        return v


class BankStatement(BaseModel):
    account_number: str | None = None
    currency: str = Field(default="BDT", min_length=3, max_length=3)
    opening_balance: Decimal
    closing_balance: Decimal
    transactions: list[BankTransaction] = Field(default_factory=list)


def check_v18_bank_statement(
    stmt: BankStatement,
    *,
    tolerance: Decimal = Decimal("0.01"),
) -> list[Issue]:
    """V18: opening + credits - debits = closing, and running balance holds on every row."""
    issues: list[Issue] = []
    running = stmt.opening_balance
    total_credits = Decimal("0")
    total_debits = Decimal("0")

    for idx, tx in enumerate(stmt.transactions):
        total_credits += tx.credit
        total_debits += tx.debit
        expected = running + tx.credit - tx.debit
        if abs(tx.balance - expected) > tolerance:
            issues.append(
                Issue(
                    "V18",
                    "hard",
                    (f"transactions[{idx}].balance",),
                    f"Running balance mismatch at row {idx}",
                    expected=f"{expected:.2f}",
                    actual=f"{tx.balance:.2f}",
                )
            )
        running = expected

    expected_closing = stmt.opening_balance + total_credits - total_debits
    if abs(stmt.closing_balance - expected_closing) > tolerance:
        issues.append(
            Issue(
                "V18",
                "hard",
                ("closing_balance",),
                "Statement closing balance disagrees with opening + credits - debits",
                expected=f"{expected_closing:.2f}",
                actual=f"{stmt.closing_balance:.2f}",
            )
        )
    return issues


def is_pdf_password_protected(data: bytes) -> bool:
    """Return True when PDF bytes are encrypted and require a password to read."""
    if not data.lstrip().startswith(b"%PDF"):
        return False
    reader = PdfReader(io.BytesIO(data))
    if not reader.is_encrypted:
        return False
    # Some PDFs use an empty owner/user password; if empty decrypt fails, user password is required
    try:
        return reader.decrypt("") == 0
    except Exception:
        return True


def unlock_pdf_bytes(data: bytes, password: str) -> bytes:
    """Decrypt a password-protected PDF and return unencrypted PDF bytes."""
    reader = PdfReader(io.BytesIO(data))
    if not reader.is_encrypted:
        return data
    if reader.decrypt(password) == 0:
        raise ValueError("Invalid PDF password")
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()
