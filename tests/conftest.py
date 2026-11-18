"""Import-Pfade so setzen, dass die Tests das Plugin als Paket UND standalone laden koennen."""
import os
import sys

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGINS_ROOT = os.path.dirname(PLUGIN_DIR)

for path in (PLUGIN_DIR, PLUGINS_ROOT):
    if path not in sys.path:
        sys.path.insert(0, path)
