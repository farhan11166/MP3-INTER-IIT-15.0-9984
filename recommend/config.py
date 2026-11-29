"""Every number that decides a recommendation. They are choices, not facts: change them here and nowhere else."""

# What counts as "best overall outcome": the highest portfolio score (scoring/) among portfolios that pass the guards.
LASTS_TOLERANCE = 0.02          # guard: money must last at least as often as today's portfolio, less this
MIN_POINTS_GAIN = 3.0           # a switch must beat the current portfolio by at least this many score points
MIN_BATCH_WINS = 4              # ...and win in at least this many of the 5 draw batches (score steadiness)

# Moves tried on each holding
HIGH_COST = 0.004               # yearly expense + advisory + contract fee above which a cheaper copy is tried
LOW_COST_EXPENSE = {"EQUITY": 0.0003, "BOND": 0.0005}
CONCENTRATED_ABOVE = 0.25       # an undiversified holding above this share of the portfolio is trimmed...
TRIM_TO = 0.15                  # ...down to this share, the rest going into an index fund
EQUITY_TOLERANCE = 0.15         # equity share this far from the age-based target is moved back toward it
MIN_MOVE_VALUE = 1000.0         # ignore moves smaller than this many dollars
DRAWS_SCREEN, DRAWS_FINAL = 40, 100   # random draws for the first screen of single moves, and for the final contest
