"""Postgres pg_trgm's strict_word_similarity, in Python.

Production runs the real function. SQLite (tests, local dev) has none, so
app.db.session registers this one under the same name, and a search behaves
the same on both. The numbers match pg_trgm 1.6 (tests/test_fuzzy_search.py).

A string's trigrams are those of its words (runs of letters and digits,
lowercased), each padded with two spaces in front and one behind. The score
is the best Jaccard overlap between the trigrams of `needle` and those of any
run of whole words in `haystack`: "starbuks" scores 0.58 against "Starbucks
Coffee #1234", the extent "starbucks".
"""

import re
from functools import lru_cache
from typing import FrozenSet, List, Optional

_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def _words(text: Optional[str]) -> List[str]:
    return _WORD.findall((text or "").lower())


@lru_cache(maxsize=4096)
def _trigrams(words: tuple) -> FrozenSet[str]:
    grams = set()
    for word in words:
        padded = f"  {word} "
        grams.update(padded[i : i + 3] for i in range(len(padded) - 2))
    return frozenset(grams)


def strict_word_similarity(needle: Optional[str], haystack: Optional[str]) -> float:
    want = _trigrams(tuple(_words(needle)))
    words = _words(haystack)
    if not want or not words:
        return 0.0
    best = 0.0
    for start in range(len(words)):
        for end in range(start + 1, len(words) + 1):
            have = _trigrams(tuple(words[start:end]))
            shared = len(want & have)
            best = max(best, shared / (len(want) + len(have) - shared))
    return best
