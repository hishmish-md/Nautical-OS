"""Bootstrap import path for overlay/usr/lib/nautical-recovery during unit tests."""

from pathlib import Path
import sys

_LIB_DIR = Path(__file__).resolve().parent.parent / "overlay" / "usr" / "lib" / "nautical-recovery"
if str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))
