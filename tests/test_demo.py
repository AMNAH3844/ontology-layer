"""The demo script should keep working, because the README tells people to run it."""

from __future__ import annotations

import importlib.util
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "examples" / "finvantage" / "demo.py"


def load_demo():
    spec = importlib.util.spec_from_file_location("finvantage_demo", DEMO)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_demo_runs_and_answers_all_three_questions(capsys):
    load_demo().main()
    out = capsys.readouterr().out

    assert "check_answerable -> answerable" in out
    assert "10 of 40 vehicles are due" in out
    assert "no term for: credit" in out
    assert "does not invent a number" in out


def test_demo_finds_a_customer_over_mileage_with_missed_payments(capsys):
    load_demo().main()
    out = capsys.readouterr().out
    assert "matching customer(s)" in out
    assert "miles over" in out
    assert "missed payment(s)" in out
