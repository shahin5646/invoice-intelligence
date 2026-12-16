from decimal import Decimal

import pytest

from app.money.parsing import in_evidence, parse_amount


@pytest.mark.parametrize("printed, expected", [
    ("₹ 1,18,000.00", "118000.00"), ("Tk. 12,34,567/-", "1234567"), ("$1,234,567.89", "1234567.89"),
    ("৳ ১,১৮,০০০.৫০", "118000.50"), ("BDT 500", "500"), ("-250.00", "-250.00"),
    ("1.234,56", None), ("1,23", None), ("12.345", None), ("abc", None),
])
def test_parse_amount(printed, expected):
    assert parse_amount(printed) == (None if expected is None else Decimal(expected))


@pytest.mark.security
@pytest.mark.parametrize("value, line, found", [
    ("100", "Total 100", True), ("100", "Total 1,100", False), ("100", "Total 1000", False),
    ("100", "Qty 100.50", False), ("1,18,000.00", "Grand Total ₹1,18,000.00", True),
    ("1,18,000.00", "মোট ১,১৮,০০০.০০ টাকা", True), ("INV/24-25/0412", "No: INV/24-25/0412  Date", True),
    ("118", "Total 118.", True),
])
def test_evidence(value, line, found):
    assert in_evidence(value, [line]) is found
