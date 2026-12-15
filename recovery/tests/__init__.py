"""Unit test package for Nautical Recovery (uses temporary fixtures only)."""

from pathlib import Path
import sys

_LIB_DIR = Path(__file__).resolve().parent.parent / "overlay" / "usr" / "lib" / "nautical-recovery"
if str(_LIB_DIR) not in sys.path:
    sys.path.insert(0, str(_LIB_DIR))
