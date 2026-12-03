"""Every number that decides a recommendation. They are choices, not facts: change them here and nowhere else."""

# What counts as "best overall outcome": the highest portfolio score (scoring/) among portfolios that pass the guards.
LASTS_TOLERANCE = 0.02          # guard: money must last at least as often as today's portfolio, less this
MIN_POINTS_GAIN = 0.0   # a change may not score lower than the current portfolio
MIN_MONEY_GAIN, MIN_MONEY_GAIN_SHARE = 1000.0, 0.01   # and must leave at least this much more after tax at the last age:
                                                     # the larger of $1,000 and 1% of the current portfolio's median
MIN_BATCH_WINS = 4              # ...and win in at least this many of the 5 draw batches (score steadiness)
MIN_YEARS_LONGER = 0.5          # when the current portfolio runs out in every draw, a change that makes the money last
                                # this many more years on average counts as worth it (there is no wealth at the last age to compare)
MIN_DOLLAR_GAIN = 100.0         # a suggested proposal must beat the current portfolio on its goal by this many dollars

# Moves tried on each holding
HIGH_COST = 0.004               # yearly expense + advisory + contract fee above which a cheaper copy is tried
LOW_COST_EXPENSE = {"EQUITY": 0.0003, "BOND": 0.0005}
CONCENTRATED_ABOVE = 0.25       # an undiversified holding above this share of the portfolio is trimmed...
TRIM_TO = 0.15                  # ...down to this share, the rest going into an index fund
from assets import MIX_BAND as EQUITY_TOLERANCE  # noqa: E402,F401  equity share this far from the age target is moved back (the engine's withdrawal order uses the same band)
MIN_MOVE_VALUE = 1000.0         # ignore moves smaller than this many dollars
DRAWS_SCREEN, DRAWS_FINAL = 40, 100   # random draws for the first screen of single moves, and for the final contest

CONVERSION_BRACKETS = (0.12, 0.22, 0.24)   # Roth conversion candidates: fill this federal bracket each year
