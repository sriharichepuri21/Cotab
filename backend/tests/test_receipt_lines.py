"""Which receipt lines are charges (fees, tips, tax, service, discounts)."""

import pytest

from app.utils.receipt_lines import is_charge


@pytest.mark.parametrize(
    "description, price",
    [
        ("Delivery fee", 6.0),
        ("Dasher tip", 4.0),
        ("Sales tax", 1.2),
        ("Promo: $2 off", -2.0),
        ("Instant savings", -1.0),
        ("Service", 17.85),
        ("Service chrg", 17.9),
        ("SVC CHG 6%", 10.26),
        ("Serv. 7.0%", 4.2),
        ("Servi Charge 5%", 3.0),
        ("Service Charge 5% +", 3.0),
        ("VAT", 3.87),
        ("GST", 0.5),
        ("HST 13%", 2.6),
        ("PB1 10%", 18.13),
        ("Pajak (10%)", 8.5),
        ("Rounding", -0.01),
    ],
)
def test_charges(description, price):
    assert is_charge(description, price)


@pytest.mark.parametrize(
    "description, price",
    [
        ("Burger", 12.0),
        ("J.STB PROMO", 17.5),  # a promo item has a price: it's food
        ("Room service burger", 18.0),
        ("Car wash service", 15.0),
        ("Phone charger", 19.99),
        ("Thai iced tea", 4.5),
        ("Vatrushka", 3.0),
    ],
)
def test_things_bought(description, price):
    assert not is_charge(description, price)
