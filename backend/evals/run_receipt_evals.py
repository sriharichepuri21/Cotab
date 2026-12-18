#!/usr/bin/env python3
"""Run the receipt reader on a labelled set and score it.

    cd backend
    python -m evals.run_receipt_evals                  # read and score all
    python -m evals.run_receipt_evals --limit 50       # the smoke set
    python -m evals.run_receipt_evals --rescore        # score saved reads again
    RECEIPT_CHECKS_REREAD=true python -m evals.run_receipt_evals --out reread.json

The set is a folder of receipts, one folder each, holding `image.*` and
`expected.json` (the format scripts/dump_corpus.py writes). Only labels a
person checked count: `"status": "reviewed"` or `"verified": true`. Anything
else is the model's own earlier read, and scoring against it would be circular.

Reading uses the real path (extraction_service.extract_receipt, second looks
included) and costs Gemini calls; the calls are tallied here and kept out of
the app's AI usage table and daily caps. Reads are saved to --out so the set
can be rescored without calling the model again.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from evals import receipt_score  # noqa: E402

MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".heic": "image/heic",
    ".pdf": "application/pdf",
}


def labelled(corpus: Path) -> List[Path]:
    """Receipt folders whose labels a person checked, in a stable order."""
    folders = []
    for folder in sorted(p for p in corpus.iterdir() if p.is_dir()):
        label = folder / "expected.json"
        if not label.exists() or not any(folder.glob("image.*")):
            continue
        expected = json.loads(label.read_text())
        if expected.get("verified") is True or expected.get("status") == "reviewed":
            folders.append(folder)
    return folders


def gold(expected: Dict[str, Any]) -> Dict[str, Any]:
    """The label in the reader's field names (dump_corpus says purchased_at)."""
    return {**expected, "date": expected.get("date") or expected.get("purchased_at")}


def _as_dict(extraction) -> Dict[str, Any]:
    return {
        "merchant": extraction.merchant,
        "date": extraction.date,
        "total": extraction.total,
        "total_printed": extraction.total_printed,
        "subtotal": extraction.subtotal,
        "tax": extraction.tax,
        "currency": extraction.currency,
        "confidence": extraction.confidence,
        "line_items": [
            {
                "description": li.description,
                "quantity": li.quantity,
                "unit_price": li.unit_price,
                "total_price": li.total_price,
            }
            for li in extraction.line_items
        ],
    }


def read_all(folders: List[Path]) -> Dict[str, Any]:
    from app.services import ai_usage, extraction_service, receipt_checks

    spend: Counter = Counter()
    calls: Counter = Counter()

    def tally(feature, model, response, user_id=None, db=None):
        tokens_in, tokens_out = ai_usage.tokens_from(response)
        spend[model] += ai_usage.estimate_cost(model, tokens_in, tokens_out)
        calls[model] += 1

    ai_usage._factory = False  # no rows in the app's usage table, no cap checks
    ai_usage.record = tally

    reads: Dict[str, Any] = {}
    for n, folder in enumerate(folders, 1):
        image = next(folder.glob("image.*"))
        print(f"[{n}/{len(folders)}] {folder.name}", file=sys.stderr)
        try:
            extraction = extraction_service.extract_receipt(
                image.read_bytes(), MIME.get(image.suffix.lower(), "image/jpeg")
            )
        except Exception as error:  # refusals count as failed reads
            reads[folder.name] = {"error": f"{type(error).__name__}: {error}"[:200]}
            continue
        issues = receipt_checks.issues(extraction)
        reads[folder.name] = {
            "got": _as_dict(extraction),
            "checks_passed": not issues,
            "issues": [i["code"] for i in issues],
        }
    return {
        "reads": reads,
        "model_calls": dict(calls),
        "cost_usd": round(sum(spend.values()), 4),
    }


def _pct(value) -> str:
    return "n/a" if value is None else f"{100 * value:.1f}%"


def report(run: Dict[str, Any], folders: List[Path]) -> str:
    scores = []
    for folder in folders:
        read = run["reads"].get(folder.name)
        if read is None:
            continue
        expected = gold(json.loads((folder / "expected.json").read_text()))
        scores.append(
            receipt_score.score_receipt(
                folder.name, expected, read.get("got"), read.get("checks_passed")
            )
        )
    s = receipt_score.summarize(scores)
    se = {
        m: receipt_score.bootstrap_se(scores, m)
        for m in ("line_f1", "silently_wrong_rate")
    }
    fields = "\n".join(
        f"| {name} | {_pct(value)} |" for name, value in s["fields"].items()
    )
    worst = sorted(
        (x for x in scores if x.wrong),
        key=lambda x: (not x.failed, x.matched_lines - x.expected_lines),
    )[:10]
    misses = "\n".join(
        f"- `{x.receipt_id[:8]}` "
        + (
            "read failed"
            if x.failed
            else f"total {'ok' if x.total_right else 'WRONG'}, lines "
            f"{x.matched_lines}/{x.expected_lines} matched, "
            f"{x.predicted_lines} predicted, checks "
            f"{'passed' if x.checks_passed else 'flagged'}"
        )
        for x in worst
    )

    def with_se(metric: str) -> str:
        err = se[metric]
        return _pct(s[metric]) + ("" if err is None else f" ± {100 * err:.1f}")

    calls = sum(run.get("model_calls", {}).values())
    return f"""# Receipt eval

{s['receipts']} labelled receipts · {s['failed_reads']} failed reads · \
{calls} model calls ({calls / max(len(scores), 1):.2f} per receipt) · \
${run.get('cost_usd', 0):.4f}

## Money filed wrong

| Metric | Value |
|---|---|
| Receipts fully right (total and every line) | {_pct(s['receipts_fully_right'])} |
| Silently wrong (wrong, and the checks passed) | {with_se('silently_wrong_rate')} |
| Checks pass rate | {_pct(s['checks_pass_rate'])} |
| Check precision (flagged receipts that are wrong) | {_pct(s['check_precision'])} |
| Check recall (wrong receipts that were flagged) | {_pct(s['check_recall'])} |

## Line items

| Metric | Value |
|---|---|
| F1 | {with_se('line_f1')} |
| Precision | {_pct(s['line_precision'])} |
| Recall | {_pct(s['line_recall'])} |
| Hallucinated lines | {_pct(s['hallucinated_line_rate'])} |
| Missed lines | {_pct(s['missed_line_rate'])} |

## Fields

| Field | Accuracy |
|---|---|
{fields}

## Wrong receipts (up to 10)

{misses or '- none'}
"""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--corpus", type=Path, default=BACKEND / "corpus")
    parser.add_argument("--out", type=Path, default=BACKEND / "corpus" / "reads.json")
    parser.add_argument("--limit", type=int, help="only the first N (smoke set)")
    parser.add_argument(
        "--rescore", action="store_true", help="score saved reads, no model calls"
    )
    args = parser.parse_args()

    # Production keys (Gemini) only when run as a script, never on import:
    # tests import this module and must keep their own database.
    env = BACKEND / ".env.production"
    if env.exists():
        from dotenv import dotenv_values

        for key, value in dotenv_values(str(env)).items():
            if key and value is not None and key not in os.environ:
                os.environ[key] = value

    if not args.corpus.is_dir():
        sys.exit(f"No receipt set at {args.corpus}. Run scripts/dump_corpus.py first.")
    folders = labelled(args.corpus)[: args.limit]
    if not folders:
        sys.exit(
            "No hand-checked labels: mark receipts reviewed in the app, or set "
            '"verified": true in their expected.json after checking them.'
        )
    if args.rescore:
        run = json.loads(args.out.read_text())
    else:
        run = read_all(folders)
        args.out.write_text(json.dumps(run, indent=2))
        print(f"Saved reads to {args.out}", file=sys.stderr)
    print(report(run, folders))


if __name__ == "__main__":
    main()
