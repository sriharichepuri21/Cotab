"""Grade Tabby by what the account looks like afterwards, not by tool names.

After the conversation, Tabby's plan is approved and run, the way the app's
Approve button does. The account is then compared with the account the
correct ("gold") plan produces on the same seed, as in tau-bench (Yao et al.,
2024): a split with the right tool but the wrong amount, person or tab fails,
and so does any change nobody asked for (a minefield, after ToolSandbox).

The snapshot holds what a person would notice, keyed by names, not ids:
balances, tabs and their members, every receipt (date, total, category,
status, items, which tabs it is split on), budgets, rules, the profile and
how many things Tabby remembers.

pass^k (tau-bench): with n runs of a case and c passes, the chance that k
runs in a row all pass is C(c, k) / C(n, k); averaged over cases it shows
whether Tabby is reliable, not only sometimes right.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from math import comb
from typing import Any, Dict, List, Optional, Sequence

from app.models import (
    Budget,
    Receipt,
    ReceiptLineItem,
    ReceiptSplit,
    SplitMember,
    TabbyMemory,
    TabbyRule,
    User,
)
from app.services import split_service, tabby_agent

PROFILE = ("full_name", "pay_handles", "avatar_look", "avatar_mood", "tabby_reacts")


def _live(query, model):
    deleted = getattr(model, "deleted_at", None)
    return query.filter(deleted.is_(None)) if deleted is not None else query


def _text(value: Any) -> str:
    return " ".join(str(value or "").lower().split())


def _params(raw: Any) -> str:
    try:
        return json.dumps(json.loads(raw or "{}"), sort_keys=True).lower()
    except ValueError:
        return _text(raw)


def snapshot(db, user_id: str) -> Dict[str, Any]:
    db.expire_all()
    tabs = {}
    tab_name = {}
    for group in split_service.groups_for_user(db, user_id):
        members = _live(db.query(SplitMember), SplitMember).filter(
            SplitMember.group_id == group.id
        )
        tabs[_text(group.name)] = sorted(_text(m.name) for m in members)
        tab_name[group.id] = _text(group.name)

    receipts: Dict[str, List[Any]] = {}
    for r in _live(db.query(Receipt), Receipt).filter(Receipt.user_id == user_id):
        items = sorted(
            (
                _text(li.item_name or li.description),
                round(float(li.total_price or 0), 2),
            )
            for li in db.query(ReceiptLineItem).filter_by(receipt_id=r.id)
        )
        splits = sorted(
            tab_name.get(s.group_id, "?")
            for s in _live(db.query(ReceiptSplit), ReceiptSplit).filter(
                ReceiptSplit.receipt_id == r.id
            )
        )
        receipts.setdefault(_text(r.merchant), []).append(
            [
                r.purchased_at.date().isoformat() if r.purchased_at else None,
                round(float(r.total or 0), 2),
                _text(r.category),
                r.status,
                items,
                splits,
            ]
        )
    for rows in receipts.values():
        rows.sort(key=json.dumps)

    user = db.get(User, user_id)
    return {
        "owes": {
            _text(row["person"]): row["net"]
            for row in split_service.owner_net_balances(db, user_id)
            if abs(row["net"]) >= 0.005
        },
        "tabs": tabs,
        "receipts": receipts,
        "budgets": {
            f"{b.level}:{_text(b.target)}:{b.period}": round(float(b.amount), 2)
            for b in _live(db.query(Budget), Budget).filter(Budget.user_id == user_id)
        },
        "rules": sorted(
            f"{_text(r.store)}|{r.action}|{_params(r.params)}"
            for r in _live(db.query(TabbyRule), TabbyRule).filter(
                TabbyRule.user_id == user_id, TabbyRule.active.isnot(False)
            )
        ),
        "profile": {k: _text(getattr(user, k, None)) for k in PROFILE},
        "memories": _live(db.query(TabbyMemory), TabbyMemory)
        .filter(TabbyMemory.user_id == user_id)
        .count(),
    }


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 0.011
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b))
    return a == b


def differences(got: Dict[str, Any], want: Dict[str, Any]) -> List[str]:
    """Where `got` differs from `want`, one short line each."""
    out = []
    for part in want:
        g, w = got.get(part), want[part]
        if isinstance(w, dict):
            for key in sorted(set(g or {}) | set(w)):
                a, b = (g or {}).get(key), w.get(key)
                if not _close(a, b):
                    out.append(f"{part}.{key}: {_short(a)} (want {_short(b)})")
        elif not _close(g, w):
            out.append(f"{part}: {_short(g)} (want {_short(w)})")
    return out


def _short(value: Any) -> str:
    text = json.dumps(value) if not isinstance(value, str) else value
    return text if len(text) <= 70 else text[:67] + "..."


# --- the gold plan -------------------------------------------------------------


def _receipt_ids(db, user_id: str) -> Dict[str, str]:
    """ "Costco" is the newest Costco receipt, "Costco#2" the one before."""
    rows = (
        _live(db.query(Receipt), Receipt)
        .filter(Receipt.user_id == user_id)
        .order_by(Receipt.purchased_at.desc(), Receipt.created_at)
        .all()
    )
    ids: Dict[str, str] = {}
    seen: Dict[str, int] = {}
    for r in rows:
        n = seen[r.merchant] = seen.get(r.merchant, 0) + 1
        ids[f"{r.merchant}#{n}"] = r.id
        if n == 1:
            ids[r.merchant] = r.id
    return ids


def resolve(db, user_id: str, value: Any) -> Any:
    """ "@Costco" -> that receipt's id; "@Costco/KS ORGANIC EGGS" -> the line's."""
    if isinstance(value, list):
        return [resolve(db, user_id, v) for v in value]
    if isinstance(value, dict):
        return {k: resolve(db, user_id, v) for k, v in value.items()}
    if value == "$MONTH_START":
        return datetime.now(timezone.utc).date().replace(day=1).isoformat()
    if not (isinstance(value, str) and value.startswith("@")):
        return value
    label, _, item = value[1:].partition("/")
    receipt_id = _receipt_ids(db, user_id)[label]
    if not item:
        return receipt_id
    item, _, nth = item.partition("#")
    lines = (
        db.query(ReceiptLineItem)
        .filter_by(receipt_id=receipt_id, description=item)
        .order_by(ReceiptLineItem.id)
        .all()
    )
    return lines[int(nth or 1) - 1].id


def run_gold(db, user_id: str, steps: Sequence[Dict[str, Any]]) -> None:
    """Prepare and run the correct plan. A gold plan that doesn't prepare or
    run cleanly is a broken test case, so it raises."""
    plan = tabby_agent.Plan()
    for step in steps:
        args = resolve(db, user_id, step.get("args") or {})
        result = tabby_agent.prepare(step["action"], db, user_id, args, plan)
        if result.get("status") != "added_to_plan":
            raise ValueError(f"gold {step['action']} didn't prepare: {result}")
    if plan.steps:
        done = tabby_agent.run(db, user_id, plan.steps)
        if done.get("status") != "ok":
            raise ValueError(f"gold plan didn't run: {done}")


def golds(case: Dict[str, Any]) -> Optional[List[List[Dict[str, Any]]]]:
    """The acceptable plans for a case. Asking or refusing changes nothing,
    so its gold is the empty plan. None: the final state isn't graded."""
    expect = case["expect"]
    if "gold" in case:
        return case["gold"]
    if expect.get("ask") or expect.get("no_plan"):
        return [[]]
    return None


# --- reliability ----------------------------------------------------------------


def pass_hat_k(passes: Sequence[int], trials: int, k: int) -> Optional[float]:
    """Mean over cases of C(c, k) / C(n, k): every one of k tries passes."""
    if not passes or k > trials:
        return None
    return sum(comb(c, k) / comb(trials, k) for c in passes) / len(passes)
