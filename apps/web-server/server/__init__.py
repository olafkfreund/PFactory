# PFactory Web Server

import sys
from pathlib import Path

# The server imports apps/backend modules; only the container sets PYTHONPATH (#1350).
_BACKEND = str(Path(__file__).resolve().parents[2] / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
