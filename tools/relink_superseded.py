#!/usr/bin/env python3
"""Einmalige Reparatur der superseded_by-Altzeiger (R18-15, R21-08).

    python3 tools/relink_superseded.py              # Dry-Run, oeffnet nur lesend
    python3 tools/relink_superseded.py --apply      # Backup, dann reparieren
    python3 tools/relink_superseded.py --apply --fremde-pos   # alte, aggressive Regel

Zwei Arten von Zeigern:

* ``tot`` — das Ziel existiert nicht mehr: wird auf die gueltige Zeile DERSELBEN
  Position gesetzt, sonst auf 0 ("ersatzlos verschwunden").
* ``kette`` — das Ziel ist selbst geschlossen (Kettenluecke): nur mit ``--ketten``.
* ``fremde Pos`` — das Ziel ist gueltig, steht aber auf einer anderen Position. Das
  passiert nach einem Reorder in ``replace_origins`` und ist KEIN Defekt: der Zeiger
  zeigt auf die richtige Fassung (Live-Bestand 04.12.: 38 von 38 so). Er wird deshalb
  nur gezaehlt; ``--fremde-pos`` holt das alte Umbiegen bewusst zurueck.

Nur Dokument-Origins — in Sammeltoepfen (tool, memory-tool, session:, delegation:,
plan_follow/) ist die Position bedeutungslos.

Das Backup liegt neben der DB als ``<db>.bak-relink-<datum>``.
"""
import argparse
import os
import sqlite3
import sys
import time
from urllib.request import pathname2url

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from store import DEFAULT_DB, Store  # noqa: E402


def backup(db: str) -> str:
    ziel = db + ".bak-relink-" + time.strftime("%Y%m%d-%H%M%S")
    # R20-12: Die Quelle wird nur gelesen. Eine RW-Verbindung auf die zu sichernde DB war
    # ein Schreiber ohne Store-Buchfuehrung — sie konnte als „letzter Schliesser" die
    # -wal loeschen. pathname2url haelt Sonderzeichen im Pfad aus der URI.
    src = sqlite3.connect("file:" + pathname2url(db) + "?mode=ro", uri=True)
    dst = sqlite3.connect(ziel)
    try:
        with dst:
            src.backup(dst)
    finally:
        src.close()
        dst.close()
    return ziel


def _zeile(ergebnis: dict) -> str:
    return (f"Kandidaten: {ergebnis['geprueft']} "
            f"(tot {ergebnis['tot']}, fremde Position {ergebnis['fremde_pos']}, "
            f"Kettenenden {ergebnis['kette']}), "
            f"nicht angefasst: {ergebnis.get('nicht_angefasst', 0)}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=os.environ.get("FTS5_MEMORY_DB") or DEFAULT_DB)
    ap.add_argument("--apply", action="store_true", help="aendern (sonst nur zaehlen)")
    ap.add_argument("--ketten", action="store_true",
                    help="auch Kettenenden auf geschlossene Zeilen umhaengen (ueberspringt Zwischenglieder)")
    ap.add_argument("--fremde-pos", action="store_true",
                    help="auch gueltige Zeiger auf fremder Position umbiegen (alte Regel, "
                         "schaedigt korrekte Zeiger)")
    args = ap.parse_args()

    # R21-22: '~' expandieren wie Store und miss_report — sonst galt ein existierender
    # Pfad als fehlend.
    pfad = os.path.abspath(os.path.expanduser(args.db))
    if not os.path.exists(pfad):
        print(f"DB fehlt: {args.db}")
        return 2
    optionen = {"ketten": args.ketten, "fremde_pos": args.fremde_pos}

    if not args.apply:
        # R21-19: Der Dry-Run oeffnet nur lesend. Vorher lief ein RW-Store: WAL-Modus,
        # Checkpoint beim Schliessen, neuer <db>.fts-check — "aendert nichts" war falsch.
        st = Store(pfad, read_only=True)
        try:
            vorher = st.relink_superseded(dry_run=True, **optionen)
        finally:
            st.close()
        print(_zeile(vorher))
        print("Dry-Run — nichts geaendert. Mit --apply anwenden.")
        return 0

    # Erst sichern, dann schreiben: der RW-Open selbst veraendert die Datei.
    sicherung = backup(pfad)
    print(f"Backup: {sicherung}")
    st = Store(pfad)
    try:
        vorher = st.relink_superseded(dry_run=True, **optionen)
        print(_zeile(vorher))
        if not vorher["geprueft"]:
            # R26-B10: Kettenenden/Luecken sind offen, auch wenn "geprueft" 0 ist. Vorher
            # meldete --apply hier "nichts zu tun" mit Exit 0, obwohl zwei Kettenenden
            # anfassbar waeren (dieselbe Klasse wie R21-21 im Nachher-Zweig).
            if vorher.get("nicht_angefasst"):
                print(f"offen geblieben: {vorher['nicht_angefasst']} "
                      f"(Kettenenden/Luecken — mit --ketten bzw. --fremde-pos anfassbar)")
                return 1
            print("nichts zu tun")
            return 0
        ergebnis = st.relink_superseded(dry_run=False, **optionen)
        nachher = st.relink_superseded(dry_run=True, **optionen)
        print(f"geaendert: {ergebnis['geaendert']}, offen danach: {nachher['geprueft']}")
        if nachher.get("nicht_angefasst"):
            # R21-21: Kettenenden sind offen, auch wenn 'geprueft' 0 ist. Vorher meldete
            # das Werkzeug "offen danach: 0" und Exit 0 bei zwei offenen Kettenenden.
            print(f"offen geblieben: {nachher['nicht_angefasst']} "
                  f"(Kettenenden/Luecken — mit --ketten bzw. --fremde-pos anfassbar)")
        offen = nachher["geprueft"] + nachher.get("nicht_angefasst", 0)
        return 0 if offen == 0 else 1
    finally:
        st.close()


if __name__ == "__main__":
    raise SystemExit(main())
