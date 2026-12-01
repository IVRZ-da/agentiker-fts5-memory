"""Stress: Verwerfen waehrend ein anderer Thread schreibt (nicht von pytest gesammelt).

Am 01.12.2026 beendete genau diese Sequenz den Prozess mit SIGSEGV (exit 139, 3/3),
weil `_verbindung_verwerfen()` fremde Verbindungen schloss, mit denen der andere Thread
mitten in `execute()` stand. Der Fix macht das Verwerfen kooperativ (Generation).

Aufruf:  python3 tests/stress_verwerfen.py
Exit 0 = kein Absturz, sonst 139 (SIGSEGV) oder eine Exception.
"""
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from store import Store  # noqa: E402


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="stress-verwerfen-")
    st = Store(os.path.join(tmp, "m.db"))
    for i in range(20):
        st.add("basis %d port 8080" % i)

    stop = threading.Event()
    fehler = {"adds": 0, "verwerfen": 0, "exc": []}

    def schreiber():
        i = 0
        while not stop.is_set():
            i += 1
            try:
                st.add("schreiber %d port 5" % i)
                fehler["adds"] += 1
            except Exception as exc:          # noqa: BLE001 - soll sichtbar werden
                fehler["exc"].append(f"{type(exc).__name__}: {exc}")

    def verwerfer():
        while not stop.is_set():
            st._verbindung_verwerfen()
            fehler["verwerfen"] += 1

    ta = threading.Thread(target=schreiber, name="schreiber")
    tb = threading.Thread(target=verwerfer, name="verwerfer")
    ta.start()
    tb.start()
    time.sleep(3)
    stop.set()
    ta.join(timeout=10)
    tb.join(timeout=10)

    print(f"adds={fehler['adds']} verwerfen={fehler['verwerfen']} "
          f"exceptions={len(fehler['exc'])}")
    for e in fehler["exc"][:5]:
        print("  ", e)
    st.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
