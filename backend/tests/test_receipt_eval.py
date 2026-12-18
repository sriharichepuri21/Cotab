"""The receipt eval scorer: line pairing, the money metrics and the runner."""

import json

import pytest

from evals import receipt_score as rs
from evals import run_receipt_evals as runner


def line(description, price):
    return {"description": description, "total_price": price}


# --- pairing -----------------------------------------------------------------


def test_lines_pair_one_to_one_on_price_then_text():
    expected = [line("Milk 2%", 3.99), line("Eggs dozen", 3.99), line("Bread", 2.50)]
    got = [line("EGGS DOZEN", 3.99), line("MILK 2%", 3.99)]
    assert sorted(rs.pair_lines(expected, got)) == [(0, 1), (1, 0)]


def test_lines_more_than_five_cents_apart_never_pair():
    assert rs.pair_lines([line("Milk", 3.99)], [line("Milk", 4.10)]) == []
    assert rs.pair_lines([line("Milk", 3.99)], [line("Milk", 4.03)]) == [(0, 0)]


def test_two_different_items_at_one_price_dont_pair():
    assert rs.pair_lines([line("Paper towels", 3.99)], [line("Avocado", 3.99)]) == []


def test_pairing_finds_the_best_overall_assignment():
    # Greedy would give "Apple juice" the first $2.00 line it sees; the
    # assignment keeps both pairs.
    expected = [line("Apple", 2.00), line("Apple juice", 2.00)]
    got = [line("Apple juice", 2.00), line("Apple", 2.00)]
    assert sorted(rs.pair_lines(expected, got)) == [(0, 1), (1, 0)]


def test_more_predicted_lines_than_expected():
    expected = [line("Bread", 2.50)]
    got = [line("Bread", 2.50), line("Tax", 0.20), line("Adjustment", 1.00)]
    assert rs.pair_lines(expected, got) == [(0, 0)]


# --- one receipt and a set ----------------------------------------------------

LABEL = {
    "merchant": "Corner Market",
    "date": "2026-10-12",
    "total": 6.49,
    "subtotal": 6.49,
    "tax": 0,
    "currency": "USD",
    "line_items": [line("Bread", 2.50), line("Milk", 3.99)],
}


def test_a_perfect_read():
    s = rs.score_receipt("a", LABEL, dict(LABEL), checks_passed=True)
    assert all(s.fields.values()) and not s.wrong


def test_a_hallucinated_line_makes_the_receipt_wrong():
    got = {**LABEL, "line_items": LABEL["line_items"] + [line("Tip", 1.00)]}
    s = rs.score_receipt("a", LABEL, got, checks_passed=True)
    assert s.matched_lines == 2 and s.predicted_lines == 3 and s.wrong


def test_summary_separates_hallucinated_and_missed_lines():
    extra = {**LABEL, "line_items": LABEL["line_items"] + [line("Tip", 1.00)]}
    short = {**LABEL, "line_items": [line("Bread", 2.50)]}
    s = rs.summarize(
        [
            rs.score_receipt("a", LABEL, extra, checks_passed=True),
            rs.score_receipt("b", LABEL, short, checks_passed=True),
        ]
    )
    # 3 matched of 4 predicted and of 4 expected.
    assert s["line_precision"] == pytest.approx(0.75)
    assert s["line_recall"] == pytest.approx(0.75)
    assert s["hallucinated_line_rate"] == pytest.approx(0.25)
    assert s["line_f1"] == pytest.approx(0.75)


def test_check_precision_and_recall_and_silent_errors():
    wrong = {**LABEL, "total": 9.99}
    s = rs.summarize(
        [
            rs.score_receipt("caught", LABEL, wrong, checks_passed=False),
            rs.score_receipt("missed", LABEL, wrong, checks_passed=True),
            rs.score_receipt("false alarm", LABEL, dict(LABEL), checks_passed=False),
            rs.score_receipt("fine", LABEL, dict(LABEL), checks_passed=True),
        ]
    )
    assert s["check_precision"] == 0.5  # 1 of 2 flagged is wrong
    assert s["check_recall"] == 0.5  # 1 of 2 wrong was flagged
    assert s["silently_wrong_rate"] == 0.25


def test_a_failed_read_misses_every_line():
    s = rs.summarize([rs.score_receipt("a", LABEL, None)])
    assert s["failed_reads"] == 1 and s["line_recall"] == 0
    assert s["receipts_fully_right"] == 0


def test_bootstrap_standard_error():
    scores = [rs.score_receipt(str(i), LABEL, dict(LABEL), True) for i in range(5)]
    scores.append(rs.score_receipt("x", LABEL, None))
    assert rs.bootstrap_se(scores, "line_f1", rounds=100) > 0
    assert rs.bootstrap_se(scores[:1], "line_f1") is None


# --- the runner ---------------------------------------------------------------


def _receipt(corpus, name, **label):
    folder = corpus / name
    folder.mkdir()
    (folder / "image.jpg").write_bytes(b"img")
    (folder / "expected.json").write_text(json.dumps({**LABEL, **label}))


def test_only_hand_checked_labels_count(tmp_path):
    _receipt(tmp_path, "a", status="reviewed")
    _receipt(tmp_path, "b", status="extracted")
    _receipt(tmp_path, "c", status="extracted", verified=True)
    assert [f.name for f in runner.labelled(tmp_path)] == ["a", "c"]


def test_the_runner_reads_scores_and_keeps_usage_out_of_the_app(tmp_path, monkeypatch):
    from app.services import ai_usage, extraction_service
    from app.services.gemini_service import LineItem, ReceiptExtraction

    _receipt(tmp_path, "a", status="reviewed")
    _receipt(tmp_path, "b", status="reviewed")

    def fake(data, mime):
        assert mime == "image/jpeg"
        return ReceiptExtraction(
            merchant="Corner Market",
            date="2026-10-12",
            total=6.49,
            subtotal=6.49,
            line_items=[
                LineItem(description="Bread", total_price=2.50),
                LineItem(description="Milk", total_price=3.99),
            ],
        )

    monkeypatch.setattr(extraction_service, "extract_receipt", fake)
    monkeypatch.setattr(ai_usage, "_factory", ai_usage._factory)
    monkeypatch.setattr(ai_usage, "record", ai_usage.record)
    folders = runner.labelled(tmp_path)
    run = runner.read_all(folders)
    assert ai_usage._factory is False
    assert all(r["checks_passed"] for r in run["reads"].values())
    text = runner.report(run, folders)
    assert "2 labelled receipts" in text
    assert "| Receipts fully right (total and every line) | 100.0% |" in text


def test_fields_a_label_lacks_go_unscored():
    no_date = {k: v for k, v in LABEL.items() if k not in ("merchant", "date")}
    got = {**LABEL, "merchant": "Somewhere else", "date": "1999-01-01"}
    s = rs.score_receipt("a", no_date, got, checks_passed=True)
    assert "merchant" not in s.fields and not s.wrong
    summary = rs.summarize([s, rs.score_receipt("b", LABEL, None)])
    assert summary["fields"]["merchant"] == 0  # only b has one, and failed
    assert summary["fields"]["total"] == 0.5


# --- the CORD public set ------------------------------------------------------


def test_cord_amounts_use_a_dot_for_thousands():
    from evals.fetch_cord import money

    assert money("60.000") == 60000
    assert money("1,500") == 1500
    assert money("12,50") == 12.5
    assert money("-60.000") == -60000
    assert money(None) is None and money("") is None


def test_cord_label_keeps_priced_sub_items_and_skips_free_ones():
    from evals.fetch_cord import label

    gt = {
        "menu": [
            {
                "nm": "Jasmine MT",
                "cnt": "1",
                "price": "24,000",
                "sub": [
                    {"nm": "Coconut jelly", "price": "4,000"},
                    {"nm": "Less ice", "price": "0"},
                ],
            },
            {"nm": "Tea", "cnt": "2 x", "unitprice": "5.000"},
        ],
        "sub_total": {"subtotal_price": "38.000"},
        "total": {"total_price": "38.000"},
    }
    out = label(gt)
    assert [(li["description"], li["total_price"]) for li in out["line_items"]] == [
        ("Jasmine MT", 24000),
        ("Coconut jelly", 4000),
        ("Tea", 10000),
    ]
    assert out["total"] == 38000 and out["tax"] is None and out["verified"]


def test_free_lines_are_not_counted():
    got = {**LABEL, "line_items": LABEL["line_items"] + [line("No ice", 0)]}
    s = rs.score_receipt("a", LABEL, got, checks_passed=True)
    assert s.predicted_lines == 2 and not s.wrong
