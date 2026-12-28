"""Import-Pfade so setzen, dass die Tests das Plugin als Paket UND standalone laden koennen."""
import os
import sys
import weakref

import pytest

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS_ROOT = os.path.dirname(PLUGIN_DIR)

for path in (PLUGIN_DIR, PLUGINS_ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)

# Pre-Commit/Coverage laesst GC Verbindungen von Stores einsammeln, die ein Test nie
# geschlossen hat -> ResourceWarning "unclosed database" faellt in einen fremden Test
# (capsys-Assertion). Dieser Fixture schliesst alles, was ein Test erzeugt hat.
_TRACKED: list = []


def _wrap_store(mod) -> None:
    cls = getattr(mod, "Store", None)
    if cls is None or getattr(cls, "_tracked_original_init", None) is not None:
        return
    orig = cls.__init__

    def neu(self, *a, **k):
        orig(self, *a, **k)
        _TRACKED.append(weakref.ref(self))

    cls.__init__ = neu
    cls._tracked_original_init = orig


@pytest.fixture(autouse=True)
def _offene_stores_schliessen():
    for name in ("store", "fts5_memory.store"):
        mod = sys.modules.get(name)
        if mod is not None:
            _wrap_store(mod)
    yield
    while _TRACKED:
        r = _TRACKED.pop()
        st = r()
        if st is None:
            continue
        try:
            st.close()
        except Exception:  # pragma: no cover - Test-leak, nicht Testlogik
            pass
