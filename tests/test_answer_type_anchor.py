"""V11: Antworttyp lenkt das Snippet-Fenster (0.1.25).

Anlass: Sechs Fragen scheiterten reproduzierbar, obwohl der richtige Chunk unter den
Top-4 war. Ursache war das Fenster: es zaehlte, WIE VIELE Frageterme ein Ausschnitt
zeigt. Bei "Wie heisst die systemd-Unit fuer das lokale uncensored Modell?" stand
``llama-uncensored.service`` an Position 47, das Fenster sprang aber zu "Modell ist
Reasoning-Modell" — der Treffer war da, das Fenster sah woanders hin.
"""
import pytest

from __init__ import (
    _PATH_NAME,
    _UNIT_NAME,
    _antwort_muster,
    _snippet,
    answer_type,
    prefer_answer_type,
    term_seltenheit,
)


# ---------------------------------------------------------------- Antworttyp
@pytest.mark.parametrize("frage, erwartet", [
    ("Wie heisst die systemd-Unit fuer das lokale uncensored Modell?", "unit"),
    ("Wie heisst die systemd-Unit, die Dovecot/IMAP betreibt?", "unit"),
    ("Wo liegt der OPENCODE_GO_API_KEY?", "pfad"),
    ("Wo liegen die plan_follow-Plaene?", "pfad"),
    ("In welcher Datei steht das Dovecot-Passwort?", "pfad"),
    ("Welcher Port ist fuer Firecrawl reserviert?", "port"),
    ("Ist git push --no-verify erlaubt?", ""),
    ("Ab welcher Aufwandsgrenze muss ein Plan angelegt werden?", ""),
])
def test_answer_type(frage, erwartet):
    assert answer_type(frage) == erwartet


def test_port_schlaegt_ortsverb():
    """'Wo liegt der Port' ist eine PORT-Frage. Vorher gewann das Ortsverb und der
    Pfad-Anker suchte Dateinamen statt Portnummern (gemessen: 8/10 Port-Fragen)."""
    assert answer_type("Wo liegt der Port von Firecrawl?") == "port"
    assert answer_type("Wo ist der Port der Honcho-API?") == "port"


def test_pfad_nomen_schlaegt_port():
    """Explizites Pfad-Nomen bleibt Pfad, auch wenn 'Port' im Satz steht."""
    assert answer_type("In welcher Datei steht der Port von Firecrawl?") == "pfad"


def test_unit_schlaegt_pfad():
    """Eine Unit-Frage, die mit 'Wo liegt' beginnt, bleibt eine Unit-Frage."""
    assert answer_type("Wo liegt die systemd-Unit fuer Ollama?") == "unit"


# ---------------------------------------------------------------- Fenster-Anker
def test_fenster_zeigt_den_unit_namen():
    text = ("## llama-uncensored Betrieb (ehem. Eintrag 72) "
            "llama-uncensored.service (2026-11-11): Qwen3.6 35B. " + "x " * 200 +
            "Modell ist Reasoning-Modell, lokale Modelle laufen im modell modus.")
    sn = _snippet(text, 120, ["systemd", "unit", "lokale", "uncensored", "modell"],
                  anchor_re=_UNIT_NAME)
    assert "llama-uncensored.service" in sn


def test_anker_schraenkt_ein_statt_blind_erstes_match():
    """Bei mehreren .service-Namen muss der mit den Fragetermen gewinnen."""
    text = ("falscher.service laeuft auf port 1111. " + "filler " * 40 +
            "richtiger-dienst.service laeuft auf port 8081 mit firecrawl.")
    sn = _snippet(text, 90, ["firecrawl", "richtiger"], anchor_re=_UNIT_NAME)
    assert "richtiger-dienst.service" in sn


def test_ohne_anker_unveraendert():
    """Regression: ohne anchor_re bleibt das alte Verhalten (Term-Abdeckung)."""
    text = "alpha beta gamma " + "x " * 100 + "beta gamma delta"
    assert _snippet(text, 40, ["beta", "gamma"]) == _snippet(text, 40, ["beta", "gamma"],
                                                             None, None)


def test_kein_anker_match_faellt_zurueck():
    text = "## Kopf\n" + "inhalt " * 80
    sn = _snippet(text, 50, ["inhalt"], anchor_re=_UNIT_NAME)
    assert sn and "inhalt" in sn


# ---------------------------------------------------------------- Gewichtung
def test_term_seltenheit_gewichtet_nach_kandidaten():
    hits = [{"content": "port 8081"}, {"content": "port und pfad"}, {"content": "nichts"}]
    gew = term_seltenheit(hits, ["port", "pfad"])
    assert gew["port"] == pytest.approx(1 / 2)
    assert gew["pfad"] == pytest.approx(1 / 1)


def test_term_seltenheit_ohne_kandidaten():
    assert term_seltenheit([], ["x"]) == {}
    assert term_seltenheit([{"content": "x"}], []) == {}


# ---------------------------------------------------------------- Sortierung
def test_prefer_answer_type_pfad():
    hits = [{"content": "kein pfad hier"}, {"content": "steht in /home/jo/.hermes/.env"}]
    sortiert = prefer_answer_type("pfad", hits)
    assert sortiert[0]["content"].startswith("steht in")


def test_prefer_answer_type_pfad_ohne_treffer_bleibt():
    hits = [{"content": "a"}, {"content": "b"}]
    assert prefer_answer_type("pfad", hits) == hits


def test_antwort_muster():
    assert _antwort_muster("unit") is _UNIT_NAME
    assert _antwort_muster("pfad") is _PATH_NAME
    assert _antwort_muster("") is None
