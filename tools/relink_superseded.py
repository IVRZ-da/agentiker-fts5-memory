#!/usr/bin/env python3
"""Einmalige Reparatur der superseded_by-Altzeiger (R18-15).

    python3 tools/relink_superseded.py              # Dry-Run, aendert nichts
    python3 tools/relink_superseded.py --apply      # Backup, dann reparieren

Setzt jeden Zeiger auf die gueltige Zeile DERSELBEN Position (Regel seit R16-16);
gibt es keine, auf 0 ("ersatzlos verschwunden"). Nur Dokument-Origins — in
Sammeltoepfen (tool, memory-tool, session:, delegation:) ist die Position bedeutungslos.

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
    # R20-12: Die Quelle wird nur gelesen. Eine RW-Verbindung auf der Live-DB war der
    # vierte Schreiber ohne Store-Buchfuehrung — sie konnte als „letzter Schliesser" die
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--apply", action="store_true", help="aendern (sonst nur zaehlen)")
    ap.add_argument("--ketten", action="store_true",
                    help="auch Kettenenden auf geschlossene Zeilen umhaengen (ueberspringt Zwischenglieder)")
    args = ap.parse_args()
    if not os.path.exists(args.db):
        print(f"DB fehlt: {args.db}")
        return 2
    st = Store(args.db)
    try:
        vorher = st.relink_superseded(dry_run=True, ketten=args.ketten)
        print(f"Kandidaten: {vorher['geprueft']} "
              f"(tot {vorher['tot']}, fremde Position {vorher['fremde_pos']}, "
              f"Kettenenden {vorher['kette']})")
        if not args.apply:
            print("Dry-Run — nichts geaendert. Mit --apply anwenden.")
            return 0
        if not vorher["geprueft"]:
            print("nichts zu tun")
            return 0
        sicherung = backup(args.db)
        print(f"Backup: {sicherung}")
        ergebnis = st.relink_superseded(dry_run=False, ketten=args.ketten)
        nachher = st.relink_superseded(dry_run=True, ketten=args.ketten)
        print(f"geaendert: {ergebnis['geaendert']}, offen danach: {nachher['geprueft']}")
        return 0 if nachher["geprueft"] == 0 else 1
    finally:
        st.close()


if __name__ == "__main__":
    raise SystemExit(main())
