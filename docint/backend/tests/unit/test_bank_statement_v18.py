"""Unit tests for bank statement per-transaction schema, V18, and PDF password unlock (M10.4)."""

import io
from datetime import date
from decimal import Decimal

import pytest
from pypdf import PdfWriter

from app.bank_statements import (
    BankStatement,
    BankTransaction,
    check_v18_bank_statement,
    is_pdf_password_protected,
    unlock_pdf_bytes,
)


def _encrypted_pdf_bytes(password: str) -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.encrypt(password)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_v18_bank_statement_valid_passes():
    stmt = BankStatement(
        account_number="1234567890",
        currency="BDT",
        opening_balance=Decimal("1000.00"),
        closing_balance=Decimal("1350.00"),
        transactions=[
            BankTransaction(
                tx_date=date(2026, 12, 1),
                narration="Salary deposit",
                credit=Decimal("500.00"),
                balance=Decimal("1500.00"),
            ),
            BankTransaction(
                tx_date=date(2026, 12, 2),
                narration="Utility bill",
                debit=Decimal("150.00"),
                balance=Decimal("1350.00"),
            ),
        ],
    )
    assert check_v18_bank_statement(stmt) == []


def test_v18_bank_statement_detects_row_and_closing_mismatch():
    stmt = BankStatement(
        opening_balance=Decimal("1000.00"),
        closing_balance=Decimal("1400.00"),
        transactions=[
            BankTransaction(
                tx_date=date(2026, 12, 1),
                narration="Deposit",
                credit=Decimal("500.00"),
                balance=Decimal("1500.00"),
            ),
            BankTransaction(
                tx_date=date(2026, 12, 2),
                narration="Withdrawal",
                debit=Decimal("150.00"),
                balance=Decimal("1400.00"),  # should be 1350.00
            ),
        ],
    )
    issues = check_v18_bank_statement(stmt)
    assert len(issues) == 2
    assert all(i.rule_id == "V18" and i.severity == "hard" for i in issues)
    assert issues[0].fields == ("transactions[1].balance",)
    assert issues[1].fields == ("closing_balance",)


def test_bank_statement_password_protected_pdf_unlock():
    enc = _encrypted_pdf_bytes("secret123")
    assert is_pdf_password_protected(enc) is True

    with pytest.raises(ValueError, match="Invalid PDF password"):
        unlock_pdf_bytes(enc, "wrong")

    dec = unlock_pdf_bytes(enc, "secret123")
    assert is_pdf_password_protected(dec) is False
