"""Purchases that arrive without a receipt, starting with Apple Pay taps.

An iPhone Shortcuts automation ("When I tap a Wallet card") sends the store
and amount the moment someone pays. There is no photo and nothing for the AI
to read, so a tap costs nothing and lands on the tab instantly. If the paper
or emailed receipt turns up later, `find_tap_match` lets the upload fill this
same purchase in with its items instead of adding a second one.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config.settings import get_settings
from app.models import CaptureKey, Receipt

logger = logging.getLogger(__name__)

KEY_PREFIX = "ctb_"
MAX_KEYS = 5
# The same tap reported twice (Shortcuts can fire twice on a slow network)
# arrives within seconds; a real second purchase of the same thing is rarer.
DOUBLE_FIRE_WINDOW = timedelta(minutes=2)
# How far apart a tap and its receipt's printed date can be and still match.
MATCH_WINDOW = timedelta(days=2)

# --- keys ------------------------------------------------------------------------


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def create_key(
    db: Session, user_id: str, name: str = "iPhone"
) -> Tuple[CaptureKey, str]:
    """Make a key. The plain key is returned once and never stored."""
    plain = KEY_PREFIX + secrets.token_urlsafe(24)
    row = CaptureKey(
        user_id=user_id,
        name=(name or "iPhone").strip()[:64] or "iPhone",
        key_hash=_hash(plain),
        prefix=plain[: len(KEY_PREFIX) + 4],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row, plain


def active_keys(db: Session, user_id: str):
    return (
        db.query(CaptureKey)
        .filter(CaptureKey.user_id == user_id, CaptureKey.deleted_at.is_(None))
        .order_by(CaptureKey.created_at.desc())
        .all()
    )


def key_owner(db: Session, plain: str) -> Optional[CaptureKey]:
    """The live key matching `plain`, or None for anything unknown or revoked."""
    if not plain or not plain.startswith(KEY_PREFIX):
        return None
    return (
        db.query(CaptureKey)
        .filter(CaptureKey.key_hash == _hash(plain), CaptureKey.deleted_at.is_(None))
        .first()
    )


# --- reading what the phone sends ------------------------------------------------

_SYMBOLS = {
    "$": "USD",
    "US$": "USD",
    "€": "EUR",
    "£": "GBP",
    "₹": "INR",
    "¥": "JPY",
    "CA$": "CAD",
    "C$": "CAD",
    "A$": "AUD",
    "AU$": "AUD",
}
_CODE = re.compile(r"\b([A-Z]{3})\b")
# Only real currency codes count, so "18.64 TRIP" isn't read as currency TRI.
CURRENCY_CODES = {
    "USD",
    "EUR",
    "GBP",
    "INR",
    "CAD",
    "AUD",
    "NZD",
    "JPY",
    "CNY",
    "HKD",
    "SGD",
    "CHF",
    "SEK",
    "NOK",
    "DKK",
    "PLN",
    "CZK",
    "MXN",
    "BRL",
    "ZAR",
    "AED",
    "SAR",
    "KRW",
    "THB",
    "MYR",
    "IDR",
    "PHP",
    "VND",
    "TRY",
    "ILS",
    "NGN",
    "KES",
    "PKR",
    "BDT",
    "LKR",
    "NPR",
    "EGP",
    "ARS",
    "CLP",
    "COP",
    "PEN",
    "TWD",
    "HUF",
    "RON",
}


def parse_amount(raw: object) -> Tuple[Optional[float], Optional[str]]:
    """Read an amount the way Wallet hands it over.

    Accepts numbers and strings such as "$5.75", "5,75 €", "USD 12.00",
    "1,234.56" and "1.234,56". Returns (amount, currency or None); the amount
    is None when nothing sensible is there.
    """
    if isinstance(raw, bool):
        return None, None
    if isinstance(raw, (int, float)):
        return (float(raw), None) if raw == raw else (None, None)  # NaN check
    text = str(raw or "").strip()
    if not text:
        return None, None

    currency = None
    for symbol in sorted(_SYMBOLS, key=len, reverse=True):
        if symbol in text:
            currency = _SYMBOLS[symbol]
            break
    code = _CODE.search(text.upper())
    if code and code.group(1) in CURRENCY_CODES:
        currency = code.group(1)  # an explicit code ("EUR 12.00") beats a symbol

    digits = re.sub(r"[^\d.,\-]", "", text)
    if not re.search(r"\d", digits):
        return None, currency
    # Decide which of . and , is the decimal mark: whichever comes last, if it
    # is followed by exactly two digits (or one, as in "5,5").
    last_dot, last_comma = digits.rfind("."), digits.rfind(",")
    mark = max(last_dot, last_comma)
    if mark != -1 and 1 <= len(digits) - mark - 1 <= 2:
        whole = re.sub(r"[.,]", "", digits[:mark])
        number = f"{whole}.{digits[mark + 1:]}"
    else:
        number = re.sub(r"[.,]", "", digits)
    try:
        return float(Decimal(number)), currency
    except InvalidOperation:
        return None, currency


# Checked in order: drinks and bars first, so "Blue Bottle Coffee" and
# "Toronado Bar" don't land in dining (or "Wine Market" in groceries).
_WORDS = {
    "drinks": (
        "starbucks",
        "coffee",
        "espresso",
        "dunkin",
        "peet",
        "blue bottle",
        "philz",
        "dutch bros",
        "tim hortons",
        "caribou",
        " tea ",
        "teavana",
        "boba",
        "matcha",
        "gong cha",
        "kung fu tea",
        "tiger sugar",
        "jamba",
        "smoothie",
        "juice",
    ),
    "bars": (
        " bar ",
        " pub ",
        "tavern",
        "saloon",
        "brewery",
        "brewing",
        "taproom",
        "beer",
        "wine",
        "liquor",
        "spirits",
        "bevmo",
        "cocktail",
    ),
    "groceries": (
        "instacart",
        "market",
        "grocery",
        "safeway",
        "trader joe",
        "whole foods",
        "kroger",
        "aldi",
        "costco",
        "walmart",
        "sprouts",
        "publix",
        "wegmans",
        "lidl",
    ),
    "dining": (
        "cafe",
        "café",
        "restaurant",
        "pizza",
        "burger",
        "chipotle",
        "mcdonald",
        "taco",
        "sushi",
        "grill",
        "kitchen",
        "bakery",
        "doordash",
        "uber eats",
    ),
    "transport": (
        "shell",
        "chevron",
        "exxon",
        "bp ",
        "uber",
        "lyft",
        "parking",
        "transit",
        "metro",
        "fuel",
        "gas",
    ),
    "health": ("pharmacy", "cvs", "walgreens", "rite aid", "clinic", "dental"),
    "entertainment": (
        "cinema",
        "theatre",
        "theater",
        "amc",
        "netflix",
        "spotify",
        "steam",
    ),
    "shopping": (
        "target",
        "amazon",
        "best buy",
        "ikea",
        "apple store",
        "nike",
        "zara",
        "h&m",
    ),
    "travel": (
        "airline",
        "airways",
        "hotel",
        "airbnb",
        "marriott",
        "hilton",
        "delta",
        "united",
        "southwest",
    ),
    "utilities": (
        "electric",
        "water",
        "comcast",
        "verizon",
        "at&t",
        "t-mobile",
        "pg&e",
    ),
}


def clean_merchant(raw: str) -> str:
    """'SAFEWAY #1234' -> 'Safeway'. Store numbers and card noise go."""
    name = re.sub(
        r"\s*(#|store\s*#?|no\.?)\s*\d+.*$", "", (raw or "").strip(), flags=re.I
    )
    # Trailing store or terminal numbers without a "#": "Shell Oil 5733".
    name = re.sub(r"(\s+\d{3,})+\s*$", "", name)
    name = re.sub(r"\s{2,}", " ", name).strip(" -*")
    if name.isupper() and len(name) > 3:
        name = name.title()
    return name[:255] or "Apple Pay purchase"


def guess_category(db: Session, user_id: str, merchant: str) -> str:
    """The category this person used last time at this store, else a guess."""
    previous = (
        db.query(Receipt.category)
        .filter(
            Receipt.user_id == user_id,
            Receipt.deleted_at.is_(None),
            func.lower(Receipt.merchant) == merchant.lower(),
            Receipt.category.isnot(None),
        )
        .order_by(Receipt.created_at.desc())
        .first()
    )
    if previous and previous[0]:
        return previous[0]
    lowered = f" {merchant.lower()} "
    for category, words in _WORDS.items():
        if any(w in lowered for w in words):
            return category
    return "other"


def home_currency(db: Session, user_id: str) -> str:
    row = (
        db.query(Receipt.currency)
        .filter(Receipt.user_id == user_id, Receipt.deleted_at.is_(None))
        .order_by(Receipt.created_at.desc())
        .first()
    )
    return (row[0] if row and row[0] else "USD").upper()


def recent_same_tap(
    db: Session, user_id: str, merchant: str, total: float, now: datetime
) -> Optional[Receipt]:
    return (
        db.query(Receipt)
        .filter(
            Receipt.user_id == user_id,
            Receipt.source == "tap",
            Receipt.deleted_at.is_(None),
            func.lower(Receipt.merchant) == merchant.lower(),
            Receipt.total == total,
            Receipt.created_at >= now - DOUBLE_FIRE_WINDOW,
        )
        .first()
    )


# --- matching a later receipt to its tap -------------------------------------------


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def same_store(a: str, b: str) -> bool:
    """'Safeway' and 'SAFEWAY #1234' / 'Safeway Inc.' are the same store."""
    na, nb = _norm(clean_merchant(a)), _norm(clean_merchant(b))
    if not na or not nb:
        return False
    if na == nb or (min(len(na), len(nb)) >= 4 and (na in nb or nb in na)):
        return True
    # Short names like "CVS" or "BP": only when one name starts with the other.
    if min(len(na), len(nb)) >= 2 and (na.startswith(nb) or nb.startswith(na)):
        return True
    first_a = re.split(r"\W+", (a or "").lower().strip())[0]
    first_b = re.split(r"\W+", (b or "").lower().strip())[0]
    return len(first_a) >= 4 and first_a == first_b


def _same_order(
    candidates: List[Receipt], merchant: str, when: Optional[datetime]
) -> Optional[Receipt]:
    """The newest candidate from the same store within two days of `when`."""
    anchor = when or datetime.now(timezone.utc)
    if anchor.tzinfo is None:
        anchor = anchor.replace(tzinfo=timezone.utc)
    for receipt in candidates:
        at = receipt.purchased_at
        if at is not None and at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        if (
            at
            and abs(at - anchor) <= MATCH_WINDOW
            and same_store(receipt.merchant, merchant)
        ):
            return receipt
    return None


def find_tap_match(
    db: Session,
    user_id: str,
    merchant: str,
    total: float,
    when: Optional[datetime],
) -> Optional[Receipt]:
    """An Apple Pay tap still waiting for its receipt: same store, same total
    to the cent, within two days."""
    if not total or total <= 0:
        return None
    candidates = (
        db.query(Receipt)
        .filter(
            Receipt.user_id == user_id,
            Receipt.source == "tap",
            Receipt.deleted_at.is_(None),
            (Receipt.image_key.is_(None)) | (Receipt.image_key == ""),
            func.abs(Receipt.total - total) < 0.005,
        )
        .order_by(Receipt.purchased_at.desc())
        .all()
    )
    return _same_order(candidates, merchant, when)


def find_scanned_match(
    db: Session,
    user_id: str,
    merchant: str,
    total: float,
    when: Optional[datetime],
) -> Optional[Receipt]:
    """A photo, PDF or screenshot of the same order (same store, same total to
    the cent, within two days), so its emailed copy doesn't count twice."""
    if not total or total <= 0:
        return None
    candidates = (
        db.query(Receipt)
        .filter(
            Receipt.user_id == user_id,
            Receipt.source.in_(("photo", "pdf", "screenshot")),
            Receipt.status.in_(("extracted", "reviewed")),
            Receipt.deleted_at.is_(None),
            func.abs(Receipt.total - total) < 0.005,
        )
        .order_by(Receipt.purchased_at.desc())
        .all()
    )
    return _same_order(candidates, merchant, when)


# --- scored matching (shadow mode) ---------------------------------------------------
#
# The exact match above misses a tap whenever the card charge and the printed
# total differ: a tip added after the receipt printed, a pending amount that
# settled a few cents off, a fee. The scored match lets those through under
# rules a person can read, and refuses to guess when two taps fit equally.
# Until settings.tap_match_scored is on it only records where it would differ.

TIP_CATEGORIES = ("dining", "drinks", "bars")  # where a tip comes after the receipt
MAX_TIP = 0.35  # a charge up to 35% over a restaurant receipt can be its tip
CLOSE_DOLLARS = 0.50  # rounding, settling, small fees: 50 cents or 1%
CLOSE_SHARE = 0.01

# "SQ *BLUE BOTTLE", "TST* Joe's", "PAYPAL *NETFLIX": the payment processor's
# tag in front of the store. "AMZN Mktp US*2K3LT0": an order code after it.
_PROCESSOR_TAG = re.compile(r"^\s*[a-z]{2,7}\s?\*\s*(?=[a-z0-9])", re.I)
_ORDER_CODE = re.compile(r"\s*\*\s*[a-z0-9]*\d[a-z0-9]*\s*$", re.I)


def statement_name(raw: str) -> str:
    """The store in a card-statement name: processor tag and order code gone."""
    return _ORDER_CODE.sub("", _PROCESSOR_TAG.sub("", raw or "")).strip()


def _close(total: float) -> float:
    return max(CLOSE_DOLLARS, CLOSE_SHARE * total)


def _amount_fit(
    tap_total: float, total: float, category: Optional[str]
) -> Optional[Tuple[int, str]]:
    """(rank, reason): 0 same amount, 1 a few cents apart, 2 a tip. None: no fit."""
    gap = round(float(tap_total or 0) - total, 2)
    if abs(gap) < 0.005:
        return 0, "same amount"
    if abs(gap) <= _close(total):
        return 1, f"{gap:+.2f} apart"
    if (category or "") in TIP_CATEGORIES and 0 < gap <= MAX_TIP * total:
        return 2, f"tip of {gap:.2f} ({gap / total:.0%})"
    return None


def scored_tap_match(
    db: Session,
    user_id: str,
    merchant: str,
    total: float,
    when: Optional[datetime],
) -> Tuple[Optional[Receipt], str]:
    """The tap this receipt most likely paid for, and why; (None, why not)."""
    if not total or total <= 0:
        return None, "no total"
    low = total - _close(total) - 0.01
    high = total * (1 + MAX_TIP) + 0.01
    pool = (
        db.query(Receipt)
        .filter(
            Receipt.user_id == user_id,
            Receipt.source == "tap",
            Receipt.deleted_at.is_(None),
            (Receipt.image_key.is_(None)) | (Receipt.image_key == ""),
            Receipt.total >= low,
            Receipt.total <= high,
        )
        .all()
    )
    anchor = when or datetime.now(timezone.utc)
    if anchor.tzinfo is None:
        anchor = anchor.replace(tzinfo=timezone.utc)
    store = statement_name(merchant)
    ranked = []
    for tap in pool:
        at = tap.purchased_at
        if at is None:
            continue
        if at.tzinfo is None:
            at = at.replace(tzinfo=timezone.utc)
        apart = abs(at - anchor)
        if apart > MATCH_WINDOW or not same_store(statement_name(tap.merchant), store):
            continue
        fit = _amount_fit(tap.total, total, tap.category)
        if fit:
            ranked.append(((fit[0], abs(float(tap.total) - total), apart), tap, fit[1]))
    if not ranked:
        return None, "no tap fits"
    ranked.sort(key=lambda r: r[0])
    best = ranked[0]
    if len(ranked) > 1 and best[0][0] > 0 and ranked[1][0][0] == best[0][0]:
        return None, "two taps fit equally"
    return best[1], best[2]


@dataclass
class TapMatch:
    receipt: Optional[Receipt]
    # Set when the scored match would pick differently from the exact one.
    shadow: Optional[Dict[str, Any]] = None


def match_tap(
    db: Session,
    user_id: str,
    merchant: str,
    total: float,
    when: Optional[datetime],
) -> TapMatch:
    """The tap a new receipt fills in. The exact match decides unless
    settings.tap_match_scored is on; either way a disagreement is recorded."""
    exact = find_tap_match(db, user_id, merchant, total, when)
    try:
        scored, reason = scored_tap_match(db, user_id, merchant, total, when)
    except Exception:
        logger.exception("Scored tap match failed (user=%s)", user_id)
        return TapMatch(exact)
    shadow = None
    if (scored and scored.id) != (exact and exact.id):
        shadow = {
            "exact": exact.id if exact else None,
            "scored": scored.id if scored else None,
            "reason": reason,
        }
        logger.info(
            "Tap match: scored differs from exact (user=%s, %s)", user_id, shadow
        )
    return TapMatch(scored if get_settings().tap_match_scored else exact, shadow)
