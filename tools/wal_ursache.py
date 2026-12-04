#!/usr/bin/env python3
"""Wer loescht memory.db-wal unter einem laufenden Prozess? Labor statt Vermutung.

Verfahren je Kandidat:

1. Eine **Kopie** der DB wird angelegt (die Live-DB wird dafuer nur lesend geoeffnet).
2. Kindprozess A oeffnet den Store, haelt ihn und schreibt alle 0,3 s ``stats()``.
3. Der Elternprozess fuehrt EINEN Kandidaten aus (checkpoint, journal_mode-Wechsel,
   Fremd-Store, VACUUM, unlink).
4. Erfolgskriterium ist der **WAL-Inode** vor/nach dem Kandidaten: verschwindet er oder
   wechselt er, hat der Kandidat die WAL geloescht oder ersetzt. Der Halter-Fehler
   (``disk I/O error``) wird zusaetzlich protokolliert, ist aber seit 0.1.33 kein Beweis
   mehr — der Store erkennt den Inode-Wechsel und heilt sich beim naechsten ``_connect``.

Grenze des Labors: Ein AKTIVER Halter verhindert, dass SQLite die WAL beim Schliessen
loescht. Der reale Ausfall (R13-09, 02.12.2026) war ein Halter, dessen WAL-Verbindung
schon tot war — dann loescht der naechste Schliessende die neue WAL. ``connect_close``
wird deshalb hier widerlegt, obwohl es live gewirkt hat.

R21-02/R21-06: Seit dem WAL-Anker (0.1.52) heilt sich ein Halter nach einem
WAL-Verlust NICHT mehr von selbst — jede neue Verbindung bekommt dauerhaft
``disk I/O error``, bis der Anker erneuert oder der Prozess beendet wird. Der
Halter-Fehler ist damit wieder ein Befund und nicht nur die Folge; er wird getrennt
ausgegeben ("Halter blind geworden"). Scheitert ein Kandidat selbst (z. B. ``database
is locked``), gilt er als "nicht getestet", nicht als widerlegt.

Aufruf:  python3 tools/wal_ursache.py --labor [--keep]
         python3 tools/wal_ursache.py --inventur
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from urllib.request import pathname2url

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(HERE)
LIVE_DB = os.path.expanduser("~/.hermes/fts5_memory/memory.db")

KANDIDATEN = [
    "connect_close",
    "checkpoint_truncate",
    "journal_delete_und_zurueck",
    "fremder_store_oeffnen_schliessen",
    "vacuum",
    "wal_datei_unlink",
]


def _wal_inode(db: str) -> int | None:
    """Inode der -wal, oder None wenn sie fehlt. Das Erfolgskriterium des Labors."""
    try:
        return os.stat(db + "-wal").st_ino
    except OSError:
        return None


def _halter(db: str, dauer: float, logpfad: str) -> None:
    """Kindprozess: haelt eine Verbindung und schreibt, was passiert."""
    sys.path.insert(0, PLUGIN_DIR)
    from store import Store

    st = Store(db)
    ende = time.time() + dauer
    with open(logpfad, "w", encoding="utf-8") as fh:
        fh.write("START\n")
        fh.flush()
        while time.time() < ende:
            try:
                n = st.stats()["entries"]
                fh.write(f"OK {n}\n")
            except Exception as exc:  # noqa: BLE001 - alles soll sichtbar werden
                fh.write(f"FEHLER {type(exc).__name__}: {exc}\n")
            fh.flush()
            time.sleep(0.3)


def _kandidat(name: str, db: str) -> str:
    """Fuehrt die Operation aus, die angeblich die WAL entfernt."""
    if name == "connect_close":
        sqlite3.connect(db).close()
        return "connect+close als Fremdprozess"
    if name == "checkpoint_truncate":
        c = sqlite3.connect(db)
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        c.close()
        return "PRAGMA wal_checkpoint(TRUNCATE)"
    if name == "journal_delete_und_zurueck":
        c = sqlite3.connect(db)
        c.execute("PRAGMA journal_mode=DELETE").fetchone()
        c.execute("PRAGMA journal_mode=WAL").fetchone()
        c.close()
        return "journal_mode DELETE -> WAL"
    if name == "fremder_store_oeffnen_schliessen":
        sys.path.insert(0, PLUGIN_DIR)
        from store import Store
        st = Store(db)
        st.stats()
        st._verbindung_verwerfen()
        return "Store oeffnen + alle Verbindungen verwerfen"
    if name == "vacuum":
        c = sqlite3.connect(db)
        c.execute("VACUUM")
        c.close()
        return "VACUUM"
    if name == "wal_datei_unlink":
        p = db + "-wal"
        if os.path.exists(p):
            os.remove(p)
        return "os.remove(-wal) — der harte Fall"
    raise SystemExit(f"unbekannter Kandidat {name}")


def labor(keep: bool = False) -> int:
    tmp = tempfile.mkdtemp(prefix="wal-lab-")
    db = os.path.join(tmp, "m.db")
    # Kopie ueber die Backup-API: sieht den committeten WAL-Stand der Live-DB.
    # R14-04: mode=ro. Vorher war das ein RW-Open der Produktions-DB — genau das
    # Zugriffsmuster, das R13-09 als Ausfallursache fuehrt (der Docstring behauptete
    # das Gegenteil). Die Kopie entsteht weiter ueber die Backup-API.
    quelle = sqlite3.connect("file:" + pathname2url(os.path.abspath(LIVE_DB)) + "?mode=ro", uri=True)
    ziel = sqlite3.connect(db)
    quelle.backup(ziel)
    ziel.close()
    quelle.close()
    if os.path.exists(db + "-wal"):
        os.remove(db + "-wal")
    if os.path.exists(db + "-shm"):
        os.remove(db + "-shm")
    print(f"Labor-DB: {db} ({os.path.getsize(db)} Bytes)\n")

    ergebnis = {}
    for name in KANDIDATEN:
        log = os.path.join(tmp, f"halter-{name}.log")
        proc = subprocess.Popen([sys.executable, __file__, "--_halter", db, "7", log])
        time.sleep(2.0)                       # Halter muss stehen und schreiben
        vor = _wal_inode(db)
        try:
            beschreibung = _kandidat(name, db)
        except Exception as exc:  # noqa: BLE001
            beschreibung = f"Kandidat selbst scheiterte: {type(exc).__name__}: {exc}"
        nach = _wal_inode(db)
        time.sleep(2.5)                       # Vorfall beobachten
        proc.terminate()
        proc.wait(timeout=10)
        zeilen = open(log, encoding="utf-8").read().splitlines()
        fehler = [z for z in zeilen if z.startswith("FEHLER")]
        # Zwei getrennte Signale: hat der Kandidat die WAL entfernt/ersetzt (die Ursache),
        # und ist der Halter dadurch blind geworden (die Folge)? R21-06: Die Folge ist
        # seit dem WAL-Anker (0.1.52) wieder real — die Auswertung sagt das getrennt,
        # statt beides in "bestaetigt" zu mischen. Ein Kandidat, der selbst scheitert,
        # hat NICHTS getestet.
        wal_weg = vor is not None and nach != vor
        nicht_getestet = beschreibung.startswith("Kandidat selbst scheiterte")
        bestaetigt = wal_weg
        ergebnis[name] = {"beschreibung": beschreibung, "fehler": fehler[:2],
                          "bestaetigt": bestaetigt, "wal_weg": wal_weg,
                          "nicht_getestet": nicht_getestet,
                          "wal_vorher": vor, "wal_nachher": nach}
        if nicht_getestet:
            status = "KANDIDAT NICHT GETESTET"
        elif bestaetigt:
            status = "KANDIDAT BESTAETIGT"
        else:
            status = "KANDIDAT widerlegt  "
        print(f"{status}  {name}")
        print(f"    {beschreibung}")
        print(f"    WAL-Inode: {vor} -> {nach}"
              + ("   (geloescht/ersetzt)" if wal_weg else "   (unveraendert)"))
        if fehler:
            print(f"    Halter: {fehler[0][:110]}")

    print()
    geloescht = [k for k, v in ergebnis.items() if v["wal_weg"]]
    blind = [k for k, v in ergebnis.items() if v["fehler"]]
    offen = [k for k, v in ergebnis.items() if v["nicht_getestet"]]
    print("WAL geloescht/ersetzt:", geloescht or "keiner")
    print("Halter blind geworden:", blind or "keiner")
    if offen:
        print("nicht getestet (Kandidat scheiterte):", offen)
    if keep:
        print("Labor-Verzeichnis behalten:", tmp)
    else:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


def inventur() -> int:
    """Wer greift auf die DB zu? Aus Dateien und laufenden Prozessen, nicht aus dem Kopf."""
    print("== Zugreifer auf memory.db ==")
    try:
        # R16-13: ohne timeout blockierte ein haengendes fuser das Diagnose-Werkzeug
        # unbegrenzt. Der Scan soll hoechstens ein paar Sekunden dauern.
        out = subprocess.run(["fuser", "-v", LIVE_DB], capture_output=True, text=True,
                             timeout=10).stdout
        print(out.strip() or "(fuser ohne Ergebnis)")
    except FileNotFoundError:
        print("(fuser fehlt)")
    except subprocess.TimeoutExpired:
        print("(fuser antwortet nicht — Zeitlimit 10 s)")
    print("\n== Prozesse mit offener memory.db ==")
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        fd_dir = f"/proc/{pid}/fd"
        try:
            for fd in os.listdir(fd_dir):
                try:
                    ziel = os.readlink(f"{fd_dir}/{fd}")
                except OSError:
                    continue
                if "fts5_memory/memory.db" in ziel:
                    cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode(
                        "utf-8", "replace")[:90]
                    print(f"  PID {pid:<8} {ziel.replace('/home/jo/.hermes/fts5_memory/', '')}  <- {cmd}")
        except (PermissionError, FileNotFoundError):
            continue
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--labor", action="store_true")
    ap.add_argument("--inventur", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--_halter", nargs=3, metavar=("DB", "DAUER", "LOGFILE"))
    args = ap.parse_args()
    if args._halter:
        _halter(args._halter[0], float(args._halter[1]), args._halter[2])
        return 0
    if args.inventur:
        return inventur()
    if args.labor:
        return labor(args.keep)
    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
