"""Searches that forgive typos: pg_trgm's numbers, and every search path."""

from datetime import datetime, timedelta, timezone

import pytest

from app.models import Receipt, ReceiptLineItem
from app.services import chat_tools, receipt_query, tabby_actions, text_search
from app.utils.trigrams import strict_word_similarity

# strict_word_similarity from Postgres 18 / pg_trgm 1.6, two decimals.
PG_TRGM = [
    ("starbuks", "Starbucks", 0.58),
    ("starbucks", "Starbucks Coffee #1234", 1.00),
    ("trader joes", "Trader Joe's", 0.77),
    ("tradr joes", "Trader Joe's", 0.47),
    ("wholefoods", "Whole Foods Market", 0.64),
    ("cosco", "Costco", 0.44),
    ("star", "Starbucks", 0.36),
    ("organic eggs", "KS ORGANIC EGGS", 1.00),
    ("dunkin", "Dunkin' Donuts", 1.00),
    ("chipolte", "Chipotle Mexican Grill", 0.38),
    ("wallmart", "Walmart Supercenter", 0.70),
    ("mcdonalds", "McDonald's", 0.73),
    ("target", "Trader Joe's", 0.08),
    ("eggs", "Eggo waffles", 0.43),
    ("costco", "Cost Plus World Market", 0.50),
    ("shell", "Shake Shack", 0.20),
    ("uber", "Burma Love", 0.00),
    ("pho", "Philz Coffee", 0.25),
]


@pytest.mark.parametrize("needle, haystack, pg", PG_TRGM)
def test_the_python_copy_scores_like_pg_trgm(needle, haystack, pg):
    assert strict_word_similarity(needle, haystack) == pytest.approx(pg, abs=0.006)


def test_the_threshold_separates_typos_from_other_stores():
    wanted = ["starbuks", "trader joes", "wholefoods", "wallmart", "mcdonalds"]
    for needle, haystack, pg in PG_TRGM:
        if needle in wanted:
            assert pg >= text_search.FUZZY_MIN, needle
        elif needle not in haystack.lower():
            assert pg < text_search.FUZZY_MIN or needle in ("organic eggs", "dunkin")


# --- the searches ---------------------------------------------------------------


def _receipt(db, user, merchant, items=(), days=1):
    r = Receipt(
        user_id=user.id,
        merchant=merchant,
        total=10,
        subtotal=10,
        currency="USD",
        category="other",
        status="reviewed",
        purchased_at=datetime.now(timezone.utc) - timedelta(days=days),
    )
    db.add(r)
    db.flush()
    for name in items:
        db.add(
            ReceiptLineItem(
                receipt_id=r.id,
                user_id=user.id,
                description=name,
                quantity=1,
                unit_price=5,
                total_price=5,
            )
        )
    db.commit()
    return r


@pytest.fixture()
def month(db_session, user):
    return {
        "starbucks": _receipt(db_session, user, "Starbucks Coffee #1234", ["LATTE"]),
        "tj": _receipt(db_session, user, "Trader Joe's", ["MANDARINS"]),
        "wf": _receipt(db_session, user, "Whole Foods Market", ["ORGANIC BANANAS"]),
        "cost_plus": _receipt(db_session, user, "Cost Plus World Market", ["VASE"]),
    }


def _box(db, user, q):
    return {r.merchant for r in receipt_query.build_query(db, user.id, q=q).all()}


def test_the_search_box_forgives_typos(db_session, user, month):
    assert _box(db_session, user, "starbuks") == {"Starbucks Coffee #1234"}
    assert _box(db_session, user, "trader joes") == {"Trader Joe's"}
    assert _box(db_session, user, "wholefoods") == {"Whole Foods Market"}
    assert _box(db_session, user, "mandarns") == {"Trader Joe's"}  # an item


def test_a_search_that_finds_something_is_unchanged(db_session, user, month):
    _receipt(db_session, user, "Starbuks Kiosk")  # near "starbucks", 0.58
    assert _box(db_session, user, "starbucks") == {"Starbucks Coffee #1234"}
    assert _box(db_session, user, "star") == {
        "Starbucks Coffee #1234",
        "Starbuks Kiosk",
    }


def test_other_stores_and_short_words_stay_out(db_session, user, month):
    assert _box(db_session, user, "costco") == set()  # not Cost Plus
    assert _box(db_session, user, "tea") == set()
    assert _box(db_session, user, "target") == set()


def test_someone_elses_receipts_never_match(db_session, user, other_user, month):
    _receipt(db_session, other_user, "Starbucks")
    assert _box(db_session, user, "starbuks") == {"Starbucks Coffee #1234"}


def test_tabby_finds_a_misspelled_store_and_item(db_session, user, month):
    found = tabby_actions.find_purchases(db_session, user.id, store="wholefoods")
    assert [p["receipt_id"] for p in found["data"]["purchases"]] == [month["wf"].id]
    found = tabby_actions.find_purchases(db_session, user.id, item="mandarns")
    [purchase] = found["data"]["purchases"]
    assert purchase["receipt_id"] == month["tj"].id
    # The item it matched is listed, so Tabby can split just that line.
    assert [i["name"] for i in purchase["items"]] == ["MANDARINS"]


def test_tabby_chat_tools_forgive_typos(db_session, user, month):
    found = chat_tools.find_receipts(db_session, user.id, "trader joes")
    assert [r["merchant"] for r in found["data"]["receipts"]] == ["Trader Joe's"]
    listed = chat_tools.list_receipts(db_session, user.id, merchant="starbuks")
    assert [r["merchant"] for r in listed["data"]["receipts"]] == [
        "Starbucks Coffee #1234"
    ]
