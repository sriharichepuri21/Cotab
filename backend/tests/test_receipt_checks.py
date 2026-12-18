"""Arithmetic checks: the numbers on a receipt must agree with each other."""

from app.services.gemini_service import LineItem, ReceiptExtraction
from app.services.receipt_checks import changed_lines, issues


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


def test_a_total_the_reader_added_up_itself_is_not_checked():
    r = _receipt(26.15, lines=[("Oat milk", 1, 4.29, 4.29)])
    r.total_printed = False
    assert issues(r) == []


def test_changed_lines_are_the_prices_a_second_read_does_not_share():
    first = _receipt(
        12.0,
        lines=[("Eggs", 1, 4.0, 4.0), ("Milk", 1, 3.0, 3.0), ("Milk", 1, 3.0, 3.0)],
    )
    second = _receipt(
        12.0,
        lines=[("Eggs", 1, 4.0, 4.01), ("Milk", 1, 3.0, 3.0), ("Milk", 1, 5.0, 5.0)],
    )
    # 4.01 is within the tolerance of 4.00; one 3.00 is matched, the 5.00 is new.
    assert changed_lines(second, first) == [2]


def test_lines_a_second_read_changed_are_an_issue():
    r = _receipt(12.0, lines=[("Eggs", 1, 4.0, 4.0), ("Milk", 1, 8.0, 8.0)])
    r._reread_changes = [1]
    [issue] = issues(r)
    assert issue["code"] == "reread_changed_lines" and issue["lines"] == [1]
