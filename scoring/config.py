"""Every number that sets a score. They are choices, not facts: change them here and nowhere else."""

# Holding score, 100 points
RETURN_POINTS, RISK_POINTS, COST_POINTS, ACCESS_POINTS = 25, 25, 15, 15   # return and risk at risk tolerance 5
TRANSITION_POINTS, CONCENTRATION_POINTS = 10, 10
TOLERANCE_TILT = 10                            # points moved from risk to return at tolerance 10 (and back at 1):
                                               # tolerance 10 -> return 35 / risk 15, tolerance 1 -> return 17 / risk 33
RETURN_ZERO, RETURN_FULL = 0.02, 0.12          # yearly return before costs that earns 0 and all return points
VOL_FULL, VOL_ZERO = 0.10, 0.40                # yearly volatility that earns all and no volatility points (half of risk)
DRAWDOWN_ZERO = 0.60                           # a fall of this much earns no drawdown points (the other half of risk)
COST_ZERO = 0.02                               # yearly cost plus tax drag that earns no cost points
LOCK_ZERO_YEARS = 7                            # years of lock-up left that earn no access points
ANNUITY_ACCESS_SHARE = 0.5                     # an income annuity pays every year but its principal cannot be reached
TRANSITION_ZERO = 0.10                         # cost of leaving (or entering) a holding, as a share of its value, that earns 0
CONCENTRATION_FULL, CONCENTRATION_ZERO = 0.10, 0.50  # share of the portfolio that earns all / no concentration points
# Holdings that are not a diversified pool. Only these are marked down for being a large share of the portfolio.
UNDIVERSIFIED = {"STOCK", "CRYPTO", "GOLD", "REAL_ESTATE", "CORPORATE_BOND", "OTHER"}
QUALIFIED_TAX, ORDINARY_TAX, COLLECTIBLES_TAX = 0.15, 0.24, 0.28  # fallback flat rates, used only when the client's own cannot be worked out

# Measuring history
WINDOW_YEARS = 10
FULL_MONTHS, MIN_MONTHS = 120, 36              # full weight at 10 years; under 3 years the class assumption is used

# Portfolio score
ASSET_SHARE, SIMULATION_SHARE = 0.5, 0.5
LASTING_SHARE, LIQUIDITY_SHARE, WEALTH_SHARE = 0.4, 0.2, 0.4   # inside the simulation part
WEALTH_SCALE_YEARS = 25                        # wealth points = 1 - exp(-years of spending the median after-tax wealth
                                               # at the last age could pay / this): 63% at 25 years, 86% at 50, never
                                               # saturating, so more money always counts but with diminishing weight
                                               # (a client with no spending need is measured on the share of the
                                               # portfolio's starting real value that is left)
WITHDRAWAL_RATE = 0.04                         # income the portfolio can pay each year, as a share of its value
LIQUIDITY_FULL = 0.5                           # a margin of +50% over the need earns all liquidity points
BATCHES = 5                                    # draws are split in this many groups to show how steady the score is

# Reading a holding score: the rating, and which parts count as a strength or a weakness
RATING_STRONG, RATING_WEAK = 70, 50              # a holding scoring at least / under these is Strong / Weak, otherwise Fair
STRENGTH_AT, WEAKNESS_AT = 0.75, 0.35            # a part earning at least / at most this share of its points
HIGHLIGHTS_SHOWN = 3                             # strengths and weaknesses listed for one holding
