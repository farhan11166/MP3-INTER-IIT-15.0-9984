"""Thin wrapper kept so the old command still works. The code lives in sp_projection/.

    python "projections/S&P500/S&P_projection.py" --csv "data/S&P_500_Historical_Data.csv"   (from the repo root)
    python -m sp_projection --csv "../../data/S&P_500_Historical_Data.csv" (from projections/S&P500/)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from sp_projection.cli import main  # noqa: E402

if __name__ == "__main__":
    main()
