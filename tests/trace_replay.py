"""Compatibility import for trace regressions and their tiny C checker."""

from pathlib import Path
import sys

# CLI trace tests also run against sanitizer builds outside the Python package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'python/strahler'))
from _replay import Replay, check_input, vertices

__all__ = ['Replay', 'check_input', 'vertices']
