"""Arithmetic checks on a receipt the reader just extracted.

The reader's own confidence can't tell when the numbers are wrong, so this
checks the numbers against each other instead. Two checks, no model calls:

- each line: quantity x unit price must equal the line's total;
- the receipt: every line (items, fees, tip, minus discounts) plus tax must
  equal the printed total.

Anything off by more than TOLERANCE_CENTS becomes an issue. Issues name the
lines involved so review can highlight them. Receipts with no line items (a
card transaction screen, a tap) have nothing to add up and pass, and so does a
total the reader added up itself (nothing printed to check it against).

Adding up is not the same as being right: a model can change a price or
invent a line to make the sum work. When a second read replaced the first, the
lines it changed are an issue too, so a person checks them.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List

TOLERANCE_CENTS = 2

_TAX_LINE = re.compile(r"\b(sales\s+)?tax(es)?\b", re.IGNORECASE)


def _cents(value: Any) -> int:
    return round(float(value or 0) * 100)


def _money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    return f"{sign}${abs(cents) / 100:.2f}"


def issues(extraction) -> List[Dict[str, Any]]:
    """Every arithmetic problem in `extraction`, or [] when it adds up."""
    lines = list(getattr(extraction, "line_items", None) or [])
    found: List[Dict[str, Any]] = []

    for index, line in enumerate(lines):
        quantity = float(line.quantity or 0)
        unit = _cents(line.unit_price)
        total = _cents(line.total_price)
        # Discounts and lines without a unit price have nothing to multiply.
        if quantity <= 0 or unit <= 0 or total <= 0:
            continue
        expected = round(quantity * unit)
        if abs(expected - total) > TOLERANCE_CENTS:
            found.append(
                {
                    "code": "line_mismatch",
                    "lines": [index],
                    "expected": expected / 100,
                    "found": total / 100,
                    "message": (
                        f"{line.description or 'A line'}: {quantity:g} x "
                        f"{_money(unit)} is {_money(expected)}, line says {_money(total)}"
                    ),
                }
            )

    changed = list(getattr(extraction, "_reread_changes", None) or [])
    if changed:
        found.append(
            {
                "code": "reread_changed_lines",
                "lines": changed,
                "expected": None,
                "found": None,
                "message": (
                    f"a second read changed {len(changed)} line(s) so the receipt adds "
                    "up; check them against the photo"
                ),
            }
        )

    printed = _cents(extraction.total)
    if not lines or printed <= 0 or not getattr(extraction, "total_printed", True):
        return found

    lines_sum = sum(_cents(line.total_price) for line in lines)
    tax = _cents(extraction.tax)
    # Tax belongs in the tax field, but a reader sometimes also lists it as a
    # line. Count it once.
    if tax and any(
        _TAX_LINE.search(line.description or "")
        and abs(_cents(line.total_price) - tax) <= TOLERANCE_CENTS
        for line in lines
    ):
        tax = 0
    expected = lines_sum + tax
    if abs(expected - printed) > TOLERANCE_CENTS:
        found.append(
            {
                "code": "total_mismatch",
                "lines": list(range(len(lines))),
                "expected": expected / 100,
                "found": printed / 100,
                "message": (
                    f"lines and tax add up to {_money(expected)}, "
                    f"total says {_money(printed)}"
                ),
            }
        )
    return found


def changed_lines(chosen, other) -> List[int]:
    """Lines of `chosen` whose price appears nowhere in `other` (within the
    tolerance, each price used once): what a re-read added or changed."""
    pool = Counter(_cents(line.total_price) for line in other.line_items or [])
    changed = []
    for index, line in enumerate(chosen.line_items or []):
        cents = _cents(line.total_price)
        match = next(
            (
                p
                for p in sorted(pool, key=lambda p: abs(p - cents))
                if pool[p] and abs(p - cents) <= TOLERANCE_CENTS
            ),
            None,
        )
        if match is None:
            changed.append(index)
        else:
            pool[match] -= 1
    return changed
