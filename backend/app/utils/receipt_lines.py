"""Which receipt lines are charges on the order rather than things bought.

Delivery and service fees, tips, tax and discounts are their own lines on app
orders (Uber Eats, DoorDash, Amazon) and on restaurant bills. They aren't
products: nobody "had" the delivery fee, so a split shares them like tax, and
they never build a price history or count toward an item budget.
"""

import re

_CHARGE = re.compile(
    r"\b(fees?|tip|gratuity|tax(es)?|discounts?|coupons?|"
    r"savings?|credits?|surcharges?|"
    # Taxes by name: VAT, Canada's GST/HST/PST/QST, and those on receipts
    # read abroad (IVA, TVA, MwSt, Indonesia's PB1/PPN/pajak).
    r"vat|gst|hst|pst|qst|iva|tva|mwst|pb1|ppn|pajak)\b"
    # A restaurant's service charge, however it's shortened: "Service chrg",
    # "SVC CHG 6%", "Servi Charge 5%".
    r"|\b(service|servi|serv|svc)\.?\s*(charge|chrg|chg)\b",
    re.IGNORECASE,
)
# "Service" or "Serv. 7.0%" alone on a line is the charge; "Car wash service"
# or "Room service burger" is something bought.
_SERVICE_ALONE = re.compile(r"^\W*(service|serv|svc)\.?[\s\d.,%+]*$", re.IGNORECASE)
# A promotion that takes money off is a discount (its price is negative or
# zero); one with a price is a product: "J.STB PROMO", a promo combo.
_PROMO = re.compile(r"\bpromo(tion)?s?\b", re.IGNORECASE)


def is_charge(description: str, total_price: float = 0.0) -> bool:
    """A fee, tip, tax, service charge or discount line (any negative line is
    a discount)."""
    text, price = description or "", total_price or 0.0
    if price < 0 or _CHARGE.search(text) or _SERVICE_ALONE.match(text):
        return True
    return price <= 0 and bool(_PROMO.search(text))
