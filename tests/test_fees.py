from decimal import Decimal

import pytest

from app.fees import calculate_fee


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("10.00", "2.00"),
        ("50.00", "2.00"),
        ("66.67", "2.00"),
        ("100.00", "3.00"),
        ("1000.00", "30.00"),
        ("100.50", "3.02"),
    ],
)
def test_fee(amount, expected):
    result = calculate_fee(Decimal(amount))
    assert result == Decimal(expected)
    assert result.as_tuple().exponent == -2
