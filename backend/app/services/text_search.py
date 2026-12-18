"""Text searches that forgive typos, without changing searches that work.

Every search first looks for the words as typed (contained in the text, any
case). Only when that finds nothing does it look for text spelled nearly the
same: pg_trgm's strict_word_similarity at FUZZY_MIN or more. So "starbuks",
"trader joes", "wholefoods" and "wallmart" find their stores, and a search
that already finds something returns exactly what it did before.

FUZZY_MIN comes from real pg_trgm scores (tests/test_fuzzy_search.py): every
misspelling we want scores 0.58 or more, and the closest wrong store
("costco" -> Cost Plus World Market) 0.50. Words under MIN_FUZZY_LENGTH
("bp", "cvs", "tea") have too few trigrams to compare, so they stay exact.
"""

from __future__ import annotations

from typing import Callable

from sqlalchemy import func, or_, text
from sqlalchemy.orm import Query, Session

from app.utils.trigrams import strict_word_similarity

FUZZY_MIN = 0.55
MIN_FUZZY_LENGTH = 4

_has_trigrams: dict = {}


def contains(column, term: str):
    return func.lower(column).like(f"%{term.strip().lower()}%")


def close_to(column, term: str):
    """Contains the term, or is spelled nearly like it."""
    term = term.strip()
    if len(term) < MIN_FUZZY_LENGTH:
        return contains(column, term)
    return or_(
        contains(column, term),
        func.strict_word_similarity(term.lower(), column) >= FUZZY_MIN,
    )


def is_close(term: str, value) -> bool:
    """close_to, in Python, for text already loaded."""
    term, value = term.strip().lower(), (value or "").lower()
    if term in value:
        return True
    return (
        len(term) >= MIN_FUZZY_LENGTH
        and strict_word_similarity(term, value) >= FUZZY_MIN
    )


def can_fuzz(db: Session) -> bool:
    """Whether the database has strict_word_similarity: always on SQLite
    (registered at connect); on Postgres once the pg_trgm migration ran."""
    bind = db.get_bind()
    if bind.dialect.name != "postgresql":
        return True
    if not _has_trigrams.get(bind.url):
        _has_trigrams[bind.url] = bool(
            db.execute(
                text("SELECT 1 FROM pg_proc WHERE proname = 'strict_word_similarity'")
            ).first()
        )
    return _has_trigrams[bind.url]


def exact_else_close(db: Session, query: Query, where: Callable[[bool], object]):
    """`query` filtered by where(False) (exact), or, when that finds nothing,
    by where(True) (forgiving typos)."""
    exact = query.filter(where(False))
    if not can_fuzz(db) or exact.first() is not None:
        return exact
    return query.filter(where(True))
