"""Recommend a better portfolio than the advisor's, using the portfolio score as the definition of "best overall outcome"."""
import sys
from pathlib import Path

_NEW = str(Path(__file__).resolve().parents[1] / "projections" / "new")
if _NEW not in sys.path:
    sys.path.insert(0, _NEW)
