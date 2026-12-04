"""Runde 14, R14-11/12/13: Betriebsskripte muessen ihren Exit-Code ehrlich melden.

Vorher: restart-and-verify.sh endete mit 0 trotz "PROBLEM=" im E2E-Test,
fts5_reindex.py mit 0 bei kaputtem Index ohne Rebuild, das Coverage-Gate im
Pre-Commit fiel offen aus (Warnung statt Fehler).

Die beiden Skripte lassen sich im Test nicht end-to-end starten (sudo systemctl
bzw. der Hermes-Cron-Kontext). Geprueft wird deshalb das Muster, das den Fehler
verursacht hat — ein Rueckfall-Waechter, plus verify.sh wirklich ausgefuehrt.
"""
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REINDEX = os.path.expanduser("~/.hermes/scripts/fts5_reindex.py")


def _lies(pfad):
    with open(pfad, encoding="utf-8") as fh:
        return fh.read()


def test_r14_11_restart_and_verify_prueft_die_ausgabe():
    quelle = _lies(os.path.join(ROOT, "restart-and-verify.sh"))
    assert "PROBLEM=" in quelle, "E2E-Problem wird nicht geprueft"
    # R21-26: Der alte Substring-Test lief ueber den GESAMTEN Output und traf die Marker
    # im Prompt selbst ("PROBLEM=<Fehlertext>", "id=unbekannt"). Geprueft wird jetzt die
    # Antwortzeile mit verankertem Muster und einer numerischen id.
    assert "antwort=" in quelle, "Antwortzeile wird nicht isoliert"
    assert "(^|[[:space:]])PROBLEM=" in quelle
    assert "id=[0-9]+" in quelle, "id wird nicht numerisch geprueft"
    assert "exit 1" in quelle, "kein Fehler-Exit"
    # Der alte Fehler: Ausgabe nur durch tail, ohne Zuweisung an eine Variable.
    assert 'out="$(timeout 180 hermes' in quelle, "Output wird nicht eingesammelt"


def test_r14_12_reindex_meldet_kaputten_index():
    if not os.path.exists(REINDEX):
        return  # Skript liegt ausserhalb des Plugins (eigener Ort, eigener Commit)
    quelle = _lies(REINDEX)
    assert 'if not health["rebuilt"]:' in quelle, "Rebuild-Fehler wird nicht gewertet"
    idx = quelle.index('if not health["rebuilt"]:')
    assert "fehler = 1" in quelle[idx:idx + 80]
    assert "return fehler" in quelle, "Exit-Code bleibt hart 0"


def test_r14_13_coverage_gate_blockiert():
    quelle = _lies(os.path.join(ROOT, ".githooks", "pre-commit"))
    idx = quelle.index("pytest-cov fehlt")
    umfeld = quelle[max(0, idx - 200):idx + 200]
    assert "errors.append" in umfeld, "Coverage-Gate faellt noch offen aus"
    assert "warnings.append" not in umfeld


def test_verify_sh_scheitert_ohne_db():
    """End-to-end: ohne DB darf das Skript nicht mit 0 enden."""
    import tempfile
    with tempfile.TemporaryDirectory() as home:
        res = subprocess.run(["bash", os.path.join(ROOT, "verify.sh")],
                             capture_output=True, text=True,
                             env=dict(os.environ, HOME=home), timeout=180)
    assert res.returncode == 1, f"verify.sh exit {res.returncode} ohne DB"
    assert "FEHLER" in res.stdout
