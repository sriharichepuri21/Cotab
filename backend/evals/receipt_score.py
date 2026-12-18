"""Score receipt reads against hand-checked labels. Pure functions, no model calls.

Line items follow ReceiptBench (ACL 2026): predicted and expected lines are
paired one to one by minimum total cost (Hungarian algorithm). Two lines can
pair only when their prices are within PRICE_GATE and their text is at least
MIN_TEXT_SIM alike; anything unpaired is a hallucinated line (predicted, not
on the receipt) or a missed one (on the receipt, not predicted).

The numbers that matter most are about money filed wrong:
- silently wrong: the read is wrong (total, or any line) and the arithmetic
  checks passed, so nothing sent it to review;
- check precision / recall: how well "the checks flagged it" predicts "it is
  actually wrong". This decides whether failed checks deserve a re-read.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Sequence, Tuple

PRICE_GATE = 0.05  # ReceiptBench: pairs further apart than this can't match
MIN_TEXT_SIM = 0.5  # the price gate does most of the work; this stops two
# different $3.99 items from pairing
MONEY_TOLERANCE = 0.01
FIELDS = ("merchant", "date", "total", "subtotal", "tax", "currency")
_BIG = 1e9


# --- text and money -----------------------------------------------------------


def _words(text: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def text_similarity(a: Any, b: Any) -> float:
    """0..1: the mean of character similarity and word-order-free similarity."""
    wa, wb = _words(a), _words(b)
    if not wa and not wb:
        return 1.0
    if not wa or not wb:
        return 0.0
    plain = SequenceMatcher(None, wa, wb).ratio()
    token_sort = SequenceMatcher(
        None, " ".join(sorted(wa.split())), " ".join(sorted(wb.split()))
    ).ratio()
    return (plain + token_sort) / 2


def _money(value: Any) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def field_matches(name: str, expected: Any, got: Any) -> bool:
    if name in ("total", "subtotal", "tax"):
        return abs(_money(expected) - _money(got)) <= MONEY_TOLERANCE
    if name == "merchant":
        return text_similarity(expected, got) >= 0.8
    if name == "date":
        return str(expected or "")[:10] == str(got or "")[:10]
    return str(expected or "").strip().upper() == str(got or "").strip().upper()


# --- line pairing -------------------------------------------------------------


def _assign(cost: List[List[float]]) -> List[Tuple[int, int]]:
    """Minimum-cost one-to-one assignment (Hungarian algorithm) for an n x m
    matrix with n <= m. Returns (row, column) pairs."""
    n, m = len(cost), len(cost[0]) if cost else 0
    u, v = [0.0] * (n + 1), [0.0] * (m + 1)
    p, way = [0] * (m + 1), [0] * (m + 1)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv, used = [float("inf")] * (m + 1), [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], float("inf"), 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
    return [(p[j] - 1, j - 1) for j in range(1, m + 1) if p[j]]


def _line_cost(expected: Dict[str, Any], got: Dict[str, Any]) -> float:
    if abs(_money(expected.get("total_price")) - _money(got.get("total_price"))) > (
        PRICE_GATE
    ):
        return _BIG
    similarity = text_similarity(expected.get("description"), got.get("description"))
    return _BIG if similarity < MIN_TEXT_SIM else 1 - similarity


def pair_lines(
    expected: Sequence[Dict[str, Any]], got: Sequence[Dict[str, Any]]
) -> List[Tuple[int, int]]:
    """(expected index, predicted index) for every line pair that matches."""
    if not expected or not got:
        return []
    flip = len(expected) > len(got)
    rows, cols = (got, expected) if flip else (expected, got)
    cost = [[_line_cost(*((c, r) if flip else (r, c))) for c in cols] for r in rows]
    pairs = [(r, c) for r, c in _assign(cost) if cost[r][c] < _BIG]
    return [(c, r) for r, c in pairs] if flip else pairs


# --- one receipt and a whole set ----------------------------------------------


@dataclass
class ReceiptScore:
    receipt_id: str
    failed: bool = False  # the reader refused or crashed
    # Only fields the label has; a set without dates (say) isn't scored on them.
    fields: Dict[str, bool] = field(default_factory=dict)
    expected_lines: int = 0
    predicted_lines: int = 0
    matched_lines: int = 0
    checks_passed: Optional[bool] = None

    @property
    def total_right(self) -> bool:
        return not self.failed and self.fields.get("total", True)

    @property
    def lines_right(self) -> bool:
        return (
            not self.failed
            and self.matched_lines == self.expected_lines == self.predicted_lines
        )

    @property
    def wrong(self) -> bool:
        return not (self.total_right and self.lines_right)


def _priced(lines: Any) -> List[Dict[str, Any]]:
    """Lines that carry money. A $0 line (a free topping, "no ice") changes
    nothing anyone pays, and labels often leave it out."""
    return [li for li in lines or [] if abs(_money(li.get("total_price"))) >= 0.005]


def score_receipt(
    receipt_id: str,
    expected: Dict[str, Any],
    got: Optional[Dict[str, Any]],
    checks_passed: Optional[bool] = None,
) -> ReceiptScore:
    exp_lines = _priced(expected.get("line_items"))
    labelled = [f for f in FIELDS if expected.get(f) is not None]
    if got is None:
        return ReceiptScore(
            receipt_id,
            failed=True,
            fields={f: False for f in labelled},
            expected_lines=len(exp_lines),
        )
    got_lines = _priced(got.get("line_items"))
    return ReceiptScore(
        receipt_id,
        fields={f: field_matches(f, expected.get(f), got.get(f)) for f in labelled},
        expected_lines=len(exp_lines),
        predicted_lines=len(got_lines),
        matched_lines=len(pair_lines(exp_lines, got_lines)),
        checks_passed=checks_passed,
    )


def _ratio(num: float, den: float) -> Optional[float]:
    return num / den if den else None


def summarize(scores: Sequence[ReceiptScore]) -> Dict[str, Any]:
    read = [s for s in scores if not s.failed]
    matched = sum(s.matched_lines for s in read)
    predicted = sum(s.predicted_lines for s in read)
    expected = sum(s.expected_lines for s in scores)  # failed reads miss every line
    precision, recall = _ratio(matched, predicted), _ratio(matched, expected)
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else 0.0
    checked = [s for s in read if s.checks_passed is not None]
    flagged = [s for s in checked if not s.checks_passed]
    wrong = [s for s in checked if s.wrong]
    return {
        "receipts": len(scores),
        "failed_reads": len(scores) - len(read),
        "fields": {
            f: _ratio(
                sum(s.fields.get(f, False) for s in scores),
                sum(f in s.fields for s in scores),
            )
            for f in FIELDS
        },
        "line_precision": precision,
        "line_recall": recall,
        "line_f1": f1,
        "hallucinated_line_rate": None if precision is None else 1 - precision,
        "missed_line_rate": None if recall is None else 1 - recall,
        "receipts_fully_right": _ratio(sum(not s.wrong for s in scores), len(scores)),
        "checks_pass_rate": _ratio(len(checked) - len(flagged), len(checked)),
        "silently_wrong_rate": _ratio(
            sum(s.wrong and s.checks_passed for s in checked), len(checked)
        ),
        "check_precision": _ratio(sum(s.wrong for s in flagged), len(flagged)),
        "check_recall": _ratio(sum(not s.checks_passed for s in wrong), len(wrong)),
    }


def bootstrap_se(
    scores: Sequence[ReceiptScore], metric: str, rounds: int = 500, seed: int = 0
) -> Optional[float]:
    """Standard error of a summary metric, resampling receipts. The gate rule
    (no metric drops by more than one standard error) compares against this."""
    if len(scores) < 2:
        return None
    rng = random.Random(seed)
    values = []
    for _ in range(rounds):
        value = summarize([rng.choice(scores) for _ in scores])[metric]
        if value is not None:
            values.append(value)
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return (sum((v - mean) ** 2 for v in values) / (len(values) - 1)) ** 0.5
