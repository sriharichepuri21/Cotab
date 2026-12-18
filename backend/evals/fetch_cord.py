#!/usr/bin/env python3
"""Download the CORD v2 test set as a labelled receipt set for run_receipt_evals.

    cd backend
    python -m evals.fetch_cord                 # 100 test receipts -> corpus/cord
    python -m evals.run_receipt_evals --corpus corpus/cord --out corpus/cord/reads.json

CORD (Park et al., 2019; CC BY 4.0, https://github.com/clovaai/cord) is 1,000
Indonesian receipt photos with hand-checked line items, subtotal, tax and
total, in rupiah. It has no store name or date labels, so those fields go
unscored. Prices are printed with "." as the thousands mark ("60.000" is
60,000 rupiah); a reader that takes it for 60.0 is wrong, as it would be on
the paper.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

BACKEND = Path(__file__).resolve().parent.parent
ROWS = "https://datasets-server.huggingface.co/rows"
DATASET = "naver-clova-ix/cord-v2"


def money(text: Any) -> Optional[float]:
    """CORD's printed amount as a number: "60.000" -> 60000, "12,50" -> 12.5."""
    if text is None:
        return None
    if isinstance(text, list):
        text = text[0] if text else None
        if text is None:
            return None
    s = str(text).strip()
    negative = s.startswith("-") or s.startswith("(")
    cents = re.search(r"[.,](\d{2})$", s)
    digits = re.sub(r"\D", "", s[: cents.start()] if cents else s)
    if not digits:
        return None
    value = int(digits) + (int(cents.group(1)) / 100 if cents else 0)
    return -value if negative else float(value)


def _count(text: Any) -> float:
    found = re.search(r"\d+(\.\d+)?", str(text or ""))
    return float(found.group()) if found else 1.0


def _name(value: Any) -> str:
    return " ".join(value) if isinstance(value, list) else str(value or "")


def _as_list(value: Any) -> List[Dict[str, Any]]:
    if isinstance(value, dict):
        return [value]
    return [v for v in value or [] if isinstance(v, dict)]


def label(gt_parse: Dict[str, Any]) -> Dict[str, Any]:
    """The label in the reader's field names. A menu line's price is the line
    total; priced sub-items (toppings, add-ons) are their own lines."""
    lines = []
    for item in _as_list(gt_parse.get("menu")):
        for entry in [item] + _as_list(item.get("sub")):
            price = money(entry.get("price"))
            unit = money(entry.get("unitprice"))
            qty = _count(entry.get("cnt"))
            if price is None and unit is not None:
                price = unit * qty
            if not price:
                continue
            lines.append(
                {
                    "description": _name(entry.get("nm")),
                    "quantity": qty,
                    "unit_price": unit,
                    "total_price": price,
                }
            )
    sub_total = gt_parse.get("sub_total") or {}
    total = gt_parse.get("total") or {}
    return {
        "verified": True,  # hand-checked by the dataset's authors
        "source": "CORD v2 (CC BY 4.0)",
        "currency": "IDR",
        "total": money(total.get("total_price")),
        "subtotal": money(sub_total.get("subtotal_price")),
        "tax": money(sub_total.get("tax_price")),
        "line_items": lines,
    }


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "receipt-eval"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", type=Path, default=BACKEND / "corpus" / "cord")
    parser.add_argument("--split", default="test")
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()

    args.out.mkdir(parents=True, exist_ok=True)
    saved, offset = 0, 0
    while saved < args.limit:
        query = urllib.parse.urlencode(
            {
                "dataset": DATASET,
                "config": "default",
                "split": args.split,
                "offset": offset,
                "length": min(20, args.limit - saved),
            }
        )
        rows = json.loads(_get(f"{ROWS}?{query}")).get("rows", [])
        if not rows:
            break
        for row in rows:
            index = row["row_idx"]
            gt = json.loads(row["row"]["ground_truth"])["gt_parse"]
            folder = args.out / f"{args.split}-{index:04d}"
            folder.mkdir(exist_ok=True)
            (folder / "image.jpg").write_bytes(_get(row["row"]["image"]["src"]))
            (folder / "expected.json").write_text(json.dumps(label(gt), indent=2))
            saved += 1
            print(f"[{saved}/{args.limit}] {folder.name}", file=sys.stderr)
        offset += len(rows)
    print(f"Saved {saved} receipts to {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
