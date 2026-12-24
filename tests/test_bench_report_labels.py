"""Tests fuer die Bench-Report-Labels (tests/bench.py).

Befund 2026-12-23 (Audit): die beiden Zeilen "nur always-on findet" und
"nur fts5 findet" waren vertauscht — "nur always-on" listete die 28
always-on-Misses (also Fragen, die fts5 allein loest) und "nur fts5" die
zwei Fragen, die fts5 verfehlt und always-on loest. Die Quoten selbst
waren korrekt; nur die Zuordnung der beiden Differenz-Listen nicht.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

BENCH_PATH = Path(__file__).with_name("bench.py")


def _load_bench():
    spec = importlib.util.spec_from_file_location("bench_under_test", BENCH_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bench_under_test"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def bench():
    return _load_bench()


def _kcase(fts5_misses, always_misses):
    return {
        "fts5_prefetch": {"misses": list(fts5_misses)},
        "always_on": {"misses": list(always_misses)},
    }


def test_nur_always_ist_was_fts5_verfehlt_und_always_on_loest(bench):
    # K07 fehlt bei fts5, nicht bei always-on -> "nur always-on findet".
    # P01 fehlt bei always-on, nicht bei fts5 -> "nur fts5 findet".
    case = _kcase(fts5_misses=["U08", "K07"], always_misses=["U08", "P01"])
    nur_always, nur_fts5 = bench.nur_miss_gruppen(
        case["fts5_prefetch"]["misses"], case["always_on"]["misses"]
    )
    assert nur_always == ["K07"]
    assert nur_fts5 == ["P01"]


def test_report_zeilen_sind_nicht_vertauscht(bench):
    # Regression: vor dem Fix lieferte "nur always-on" die always-on-Misses.
    case = _kcase(fts5_misses=["U08", "K07"], always_misses=["U08", "P01"])
    line_always, line_fts5 = bench.nur_miss_zeilen(case)
    assert line_always == "      nur always-on findet: K07"
    assert line_fts5 == "      nur fts5 findet:      P01"


def test_gleiche_misses_ergeben_keine_differenz(bench):
    case = _kcase(fts5_misses=["A", "B"], always_misses=["B", "A"])
    line_always, line_fts5 = bench.nur_miss_zeilen(case)
    assert line_always.split(":", 1)[1].strip() == "-"
    assert line_fts5.split(":", 1)[1].strip() == "-"


def test_docstring_nennt_die_aktuellen_always_on_kosten(bench):
    # Der Modul-Docstring sprach von 2.100 Tokens; gemessen 12.084 Zeichen
    # = ~3.021 Tokens/Turn (2026-12-23).
    doc = bench.__doc__ or ""
    assert "3.021" in doc
    assert "2.100" not in doc
