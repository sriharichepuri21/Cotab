"""Arithmetic checks: the numbers on a receipt must agree with each other."""

from app.services.gemini_service import LineItem, ReceiptExtraction
from app.services.receipt_checks import issues


def _receipt(total, tax=0, lines=()):
    return ReceiptExtraction(
        total=total,
        tax=tax,
        line_items=[
            LineItem(description=d, quantity=q, unit_price=u, total_price=t)
            for d, q, u, t in lines
        ],
    )


def test_a_receipt_that_adds_up_passes():
    r = _receipt(
        25.37,
        tax=1.38,
        lines=[
            ("Pad thai", 1, 14.00, 14.00),
            ("Spring rolls", 2, 3.50, 7.00),
            ("Service fee", 1, 0, 2.99),
            ("Promo", 1, 0, -2.00),
            ("Tip", 1, 0, 2.00),
        ],
    )
    assert issues(r) == []


def test_two_cents_of_rounding_is_allowed():
    assert issues(_receipt(10.02, lines=[("Bread", 1, 10.00, 10.00)])) == []
    assert issues(_receipt(10.03, lines=[("Bread", 1, 10.00, 10.00)]))


def test_a_missed_line_fails_the_total_and_flags_every_line():
    [issue] = issues(_receipt(26.15, lines=[("Oat milk", 1, 4.29, 4.29)]))
    assert issue["code"] == "total_mismatch"
    assert issue["lines"] == [0]
    assert issue["expected"] == 4.29 and issue["found"] == 26.15
    assert "total says $26.15" in issue["message"]


def test_a_misread_line_is_named():
    found = issues(
        _receipt(
            12.00,
            lines=[("Eggs", 1, 4.00, 4.00), ("Apples", 2, 4.00, 7.00)],
        )
    )
    line = next(i for i in found if i["code"] == "line_mismatch")
    assert line["lines"] == [1]
    assert "Apples" in line["message"]


def test_weighed_items_round_to_the_cent():
    # 2.34 lb at $1.99 is $4.6566, printed $4.66.
    assert issues(_receipt(4.66, lines=[("Bananas", 2.34, 1.99, 4.66)])) == []


def test_tax_listed_as_a_line_is_counted_once():
    r = _receipt(
        10.80, tax=0.80, lines=[("Soap", 1, 10.00, 10.00), ("Sales tax", 1, 0, 0.80)]
    )
    assert issues(r) == []


def test_nothing_to_add_up_passes():
    # A card transaction screen: a total and no lines.
    assert issues(_receipt(64.20)) == []
    # Lines but no total: the reader's own checks refuse or flag those.
    assert issues(_receipt(0, lines=[("Eggs", 1, 4.00, 4.00)])) == []
