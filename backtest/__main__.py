"""Run the backtest package from the repository root."""

import sys

from . import commands, runner

if __name__ == "__main__":
    argv = sys.argv[1:]
    action = commands.main if argv and argv[0] in {"history", "model", "forecast"} else runner.main
    raise SystemExit(action(argv))
