"""Scores for each holding and for whole portfolios (see scoring/config.py for every setting)."""
import sys
from pathlib import Path

# projections/new modules import each other by bare name (assets, projection, scenarios, taxes)
_NEW = str(Path(__file__).resolve().parents[1] / "projections" / "new")
if _NEW not in sys.path:
    sys.path.insert(0, _NEW)
