"""US federal and state income tax for one year: 2026 rules, indexed by inflation after 2026."""
from __future__ import annotations
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

TAX_YEAR = 2026
STATE_TAX_FILE = Path(__file__).resolve().parents[2] / "data" / "2026-State-Individual-Income-Tax-Rates-Brackets.xlsx"
# Federal: IRS Rev. Proc. 2025-32 (after the One Big Beautiful Bill Act). Brackets are (taxable income above, rate).
FED_BRACKETS = {
    "SINGLE": [(0, .10), (12400, .12), (50400, .22), (105700, .24), (201775, .32), (256225, .35), (640600, .37)],
    "MFJ": [(0, .10), (24800, .12), (100800, .22), (211400, .24), (403550, .32), (512450, .35), (768700, .37)],
    "HOH": [(0, .10), (17700, .12), (67450, .22), (105700, .24), (201750, .32), (256200, .35), (640600, .37)],
    "MFS": [(0, .10), (12400, .12), (50400, .22), (105700, .24), (201775, .32), (256225, .35), (384350, .37)],
}
# The federal tables are read from the files in data/ when they are there (single, MFJ and HOH brackets; the capital
# gains limits for all four statuses), so the provided data is the source. Married filing separately has no bracket
# table in the file and keeps the numbers above. FEDERAL_SOURCE says which was used.
FEDERAL_FILE = Path(__file__).resolve().parents[2] / "data" / "2026 Tax Brackets and Federal Income Tax Rates  Tax Foundation.xlsx"
LTCG_FILE = Path(__file__).resolve().parents[2] / "data" / "LTCG Tax Rates 2026.xlsx"


def read_federal_files(bracket_path: Path = FEDERAL_FILE, ltcg_path: Path = LTCG_FILE):
    """({status: [(income above, rate)]}, {status: (0% top, 15% top)}) from the two workbooks. Raises ValueError.

    Brackets come from each row's LOWER limit (a bracket starts one dollar above the previous upper limit), so a typo
    in an upper limit, such as the 758,700 beside a 768,701 start in the married-filing-jointly column, cannot
    shift a threshold."""
    try:
        return _read_federal_files(bracket_path, ltcg_path)
    except (IndexError, TypeError, KeyError) as error:  # a reshaped sheet: refuse it, do not misread it
        raise ValueError(f"the federal tax files are not in the expected layout ({error!r})") from error


def _read_federal_files(bracket_path: Path, ltcg_path: Path):
    import openpyxl
    sheet = openpyxl.load_workbook(bracket_path, read_only=True, data_only=True).worksheets[0]
    rows = [r for r in sheet.iter_rows(min_row=4, values_only=True) if isinstance(r[0], (int, float))]
    if len(rows) != 7 or [round(r[0], 2) for r in rows] != [.10, .12, .22, .24, .32, .35, .37]:
        raise ValueError(f"{bracket_path.name}: expected the seven 2026 federal rates")
    brackets = {}
    for status, column in (("SINGLE", 1), ("MFJ", 3), ("HOH", 5)):
        lows = [r[column] for r in rows]
        if any(not isinstance(v, (int, float)) for v in lows) or lows != sorted(lows) or lows[0] != 0:
            raise ValueError(f"{bracket_path.name}: unreadable lower limits for {status}")
        brackets[status] = [(0 if i == 0 else int(low) - 1, rate) for i, (low, (rate, *_)) in enumerate(zip(lows, rows))]
    sheet = openpyxl.load_workbook(ltcg_path, read_only=True, data_only=True).worksheets[0]
    rows = [r for r in sheet.iter_rows(min_row=1, values_only=True) if isinstance(r[1], (int, float))]
    if [r[1] for r in rows] != [0, .15, .2]:
        raise ValueError(f"{ltcg_path.name}: expected the 0%, 15% and 20% capital gains rows")
    ltcg = {}
    for status, column in (("SINGLE", 2), ("HOH", 4), ("MFJ", 6), ("MFS", 8)):
        zero_top, fifteen_top = rows[0][column + 1], rows[1][column + 1]
        if not (isinstance(zero_top, (int, float)) and isinstance(fifteen_top, (int, float)) and 0 < zero_top < fifteen_top):
            raise ValueError(f"{ltcg_path.name}: unreadable capital gains limits for {status}")
        ltcg[status] = (int(zero_top), int(fifteen_top))
    return brackets, ltcg


FEDERAL_SOURCE = "built-in IRS 2026 constants"
STD_DEDUCTION = {"SINGLE": 16100, "MFJ": 32200, "HOH": 24150, "MFS": 16100}
EXTRA_DEDUCTION_65 = {"SINGLE": 2050, "HOH": 2050, "MFJ": 1650, "MFS": 1650}  # per person aged 65+
SENIOR_DEDUCTION = 6000  # per person 65+, tax years 2025-2028, phased out at 6% of MAGI above:
SENIOR_PHASEOUT = {"SINGLE": 75000, "HOH": 75000, "MFJ": 150000}  # not available to MFS
LTCG_BREAKS = {"SINGLE": (49450, 545500), "MFJ": (98900, 613700), "HOH": (66200, 579600), "MFS": (49450, 306850)}
try:  # the provided files win over the built-in numbers above
    _brackets, _ltcg = read_federal_files()
    FED_BRACKETS.update(_brackets)
    LTCG_BREAKS.update(_ltcg)
    FEDERAL_SOURCE = f"{FEDERAL_FILE.name} and {LTCG_FILE.name}"
except (ImportError, OSError, ValueError, KeyError):
    pass  # no openpyxl, or a file is missing or reshaped: keep the built-in numbers
NIIT_RATE, NIIT_THRESHOLD = 0.038, {"SINGLE": 200000, "HOH": 200000, "MFJ": 250000, "MFS": 125000}  # not indexed
COLLECTIBLES_MAX = 0.28  # gold and other collectibles
EARLY_PENALTY, PENALTY_FREE_AGE = 0.10, 60  # 59 1/2 rounded up to whole ages
SS_TAXABLE_SHARE = 0.85  # the most of a Social Security benefit that can be taxed
# Provisional-income thresholds (IRC section 86; not indexed): half the benefit plus other income above the first
# makes up to 50% of the benefit taxable, above the second up to 85%. Head of household uses the single amounts;
# married filing separately (living with a spouse) has no threshold.
SS_THRESHOLDS = {"SINGLE": (25000, 34000), "HOH": (25000, 34000), "MFJ": (32000, 44000), "MFS": (0, 0)}
CAPITAL_LOSS_LIMIT = {"SINGLE": 3000, "HOH": 3000, "MFJ": 3000, "MFS": 1500}  # a net loss offsets this much ordinary income a year
SS_TAXING_STATES = {"CO", "CT", "MN", "MT", "NM", "RI", "UT", "VT"}  # tax some benefits (exemptions ignored)
# RMDs (SECURE 2.0): age 73 if born 1951-1959, 75 if born 1960 or later. IRS Uniform Lifetime Table divisors.
RMD_DIVISOR = {72: 27.4, 73: 26.5, 74: 25.5, 75: 24.6, 76: 23.7, 77: 22.9, 78: 22.0, 79: 21.1, 80: 20.2,
               81: 19.4, 82: 18.5, 83: 17.7, 84: 16.8, 85: 16.0, 86: 15.2, 87: 14.4, 88: 13.7, 89: 12.9,
               90: 12.2, 91: 11.5, 92: 10.8, 93: 10.1, 94: 9.5, 95: 8.9, 96: 8.4, 97: 7.8, 98: 7.3, 99: 6.8,
               100: 6.4, 101: 6.0, 102: 5.6, 103: 5.2, 104: 4.9, 105: 4.6}
STATE_CODES = {
    "Ala.": "AL", "Alaska": "AK", "Ariz.": "AZ", "Ark.": "AR", "Calif.": "CA", "Colo.": "CO", "Conn.": "CT",
    "Del.": "DE", "Fla.": "FL", "Ga.": "GA", "Hawaii": "HI", "Idaho": "ID", "Ill.": "IL", "Ind.": "IN",
    "Iowa": "IA", "Kans.": "KS", "Ky.": "KY", "La.": "LA", "Maine": "ME", "Md.": "MD", "Mass.": "MA",
    "Mich.": "MI", "Minn.": "MN", "Miss.": "MS", "Mo.": "MO", "Mont.": "MT", "Nebr.": "NE", "Nev.": "NV",
    "N.H.": "NH", "N.J.": "NJ", "N.M.": "NM", "N.Y.": "NY", "N.C.": "NC", "N.D.": "ND", "Ohio": "OH",
    "Okla.": "OK", "Ore.": "OR", "Pa.": "PA", "R.I.": "RI", "S.C.": "SC", "S.D.": "SD", "Tenn.": "TN",
    "Tex.": "TX", "Utah": "UT", "Vt.": "VT", "Va.": "VA", "Wash.": "WA", "W.Va.": "WV", "Wis.": "WI",
    "Wyo.": "WY", "D.C.": "DC",
}

@lru_cache(maxsize=1)
def state_tax_table(path: str = str(STATE_TAX_FILE)) -> dict:
    """Read the 2026 sheet of the Tax Foundation workbook: brackets and deductions per state.

    Returns {code: {"single": [(above, rate)], "mfj": [...], "deduction": (single, mfj), "gains_only": bool}}.
    Standard deduction and personal exemption are added together; credits ("$110 credit") are ignored.
    """
    try:
        import openpyxl
    except ImportError as error:
        raise RuntimeError("State tax needs openpyxl: pip install openpyxl") from error
    sheet = openpyxl.load_workbook(path, read_only=True, data_only=True)[str(TAX_YEAR)]
    table, current = {}, None
    for row in sheet.iter_rows(min_row=3, max_row=260, max_col=11, values_only=True):
        label = row[0].strip() if isinstance(row[0], str) else ""
        if label.startswith("(") and len(label) > 40:  # footnotes start here
            break
        name = re.sub(r"\(.*", "", label).strip()
        if name in STATE_CODES:
            current = table.setdefault(STATE_CODES[name], {"single": [], "mfj": [], "deduction": [0.0, 0.0],
                                                           "gains_only": False, "_seen": set()})
        if current is None:
            continue
        if isinstance(row[1], str) and "capital gains" in row[1].lower():
            current["gains_only"] = True
        if isinstance(row[1], (int, float)) and isinstance(row[3], (int, float)):
            current["single"].append((float(row[3]), float(row[1])))
        if isinstance(row[4], (int, float)) and isinstance(row[6], (int, float)):
            current["mfj"].append((float(row[6]), float(row[4])))
        for column, slot, key in ((7, 0, "std_s"), (8, 1, "std_m"), (9, 0, "ex_s"), (10, 1, "ex_m")):
            if isinstance(row[column], (int, float)) and key not in current["_seen"]:
                current["deduction"][slot] += float(row[column])
                current["_seen"].add(key)
    for entry in table.values():
        entry.pop("_seen")
        entry["single"].sort()
        entry["mfj"].sort()
        entry["deduction"] = tuple(entry["deduction"])
    return table

def _bracket_tax(income: float, brackets, factor: float) -> float:
    tax = 0.0
    for i, (lower, rate) in enumerate(brackets):
        lower *= factor
        upper = brackets[i + 1][0] * factor if i + 1 < len(brackets) else float("inf")
        if income > lower:
            tax += (min(income, upper) - lower) * rate
    return tax

def taxable_social_security(benefit: float, other_income: float, status: str) -> float:
    """The part of a Social Security benefit that is federally taxable (the IRS provisional-income worksheet).
    `other_income` is adjusted gross income without the benefit (tax-exempt interest is not tracked here)."""
    if benefit <= 0:
        return 0.0
    first, second = SS_THRESHOLDS[status]
    provisional = other_income + 0.5 * benefit
    if provisional <= first:
        return 0.0
    if provisional <= second:
        return min(0.5 * (provisional - first), 0.5 * benefit)
    return min(SS_TAXABLE_SHARE * benefit, SS_TAXABLE_SHARE * (provisional - second) + min(0.5 * benefit, 0.5 * (second - first)))


def net_capital(ltcg: float, collectibles: float) -> tuple[float, float, float]:
    """(long-term gain, gold gain, net loss) for the year after losses are set against gains. A loss in one group
    first cancels a gain in the other; what is left over is the net capital loss. (A short-term loss is entered as a
    long-term one, so it cancels long-term gains; a short-term gain stays in ordinary income.)"""
    if ltcg < 0 < collectibles:
        used = min(-ltcg, collectibles)
        ltcg, collectibles = ltcg + used, collectibles - used
    elif collectibles < 0 < ltcg:
        used = min(-collectibles, ltcg)
        ltcg, collectibles = ltcg - used, collectibles + used
    return max(ltcg, 0.0), max(collectibles, 0.0), -(min(ltcg, 0.0) + min(collectibles, 0.0))


def _overlap(lo: float, hi: float, a: float, b: float) -> float:
    return max(0.0, min(hi, b) - max(lo, a))

@dataclass
class Income:
    """One tax year's income, split by how it is taxed."""
    ordinary: float = 0.0  # wages, interest, IRA distributions, annuity gains, pension, rent
    qualified_div: float = 0.0  # qualified dividends (0/15/20%)
    ltcg: float = 0.0  # long-term capital gains (0/15/20%)
    collectibles: float = 0.0  # gold gains (ordinary rates, at most 28%)
    social_security: float = 0.0
    nii: float = 0.0  # net investment income for the 3.8% NIIT
    state_exempt: float = 0.0  # in `ordinary` but not taxed by the state (Treasury interest)
    state_only: float = 0.0  # taxed by the state only (out-of-state municipal interest)
    penalty_base: float = 0.0  # early distributions hit by the 10% penalty

    # field by field (not a loop over the field names): these run over a million times in one analysis
    def __add__(self, other: "Income") -> "Income":
        return Income(self.ordinary + other.ordinary, self.qualified_div + other.qualified_div, self.ltcg + other.ltcg,
                      self.collectibles + other.collectibles, self.social_security + other.social_security,
                      self.nii + other.nii, self.state_exempt + other.state_exempt, self.state_only + other.state_only,
                      self.penalty_base + other.penalty_base)

    def __sub__(self, other: "Income") -> "Income":
        return Income(self.ordinary - other.ordinary, self.qualified_div - other.qualified_div, self.ltcg - other.ltcg,
                      self.collectibles - other.collectibles, self.social_security - other.social_security,
                      self.nii - other.nii, self.state_exempt - other.state_exempt, self.state_only - other.state_only,
                      self.penalty_base - other.penalty_base)

def commodity_sale_income(gain: float, treatment: str, term: str | None = None) -> Income:
    """Classify positive gain from a verified tax treatment for a single sale."""
    if gain < 0:
        raise ValueError("Commodity sale gain must be nonnegative.")
    if treatment == "section_1256":
        return Income(ordinary=gain * 0.4, ltcg=gain * 0.6, nii=gain)
    if treatment not in {"collectibles", "standard_capital"} or term not in {"short", "long"}:
        raise ValueError("Commodity sale needs a supported tax treatment and a holding term.")
    if term == "short":
        return Income(ordinary=gain, nii=gain)
    if treatment == "collectibles":
        return Income(collectibles=gain, nii=gain)
    return Income(ltcg=gain, nii=gain)


@dataclass(frozen=True)
class TaxContext:
    status: str
    state: str
    age: int
    year: int
    index: float  # (1 + inflation) ** years since 2026

def bracket_top(status: str, rate: float, index: float) -> float:
    """Taxable ordinary income at the top of the federal bracket with this rate, in the year's dollars."""
    brackets = FED_BRACKETS[status]
    for i, (lower, r) in enumerate(brackets):
        if abs(r - rate) < 1e-9:
            return brackets[i + 1][0] * index if i + 1 < len(brackets) else float("inf")
    raise ValueError(f"no federal bracket at {rate:.0%}; the rates are {[r for _, r in brackets]}")


def tax_breakdown(inc: Income, ctx: TaxContext) -> dict:
    """Federal income tax, NIIT, 10% penalty and state tax for one year.

    A net capital loss offsets up to $3,000 ($1,500 if married filing separately) of ordinary income, and only as
    much as there is taxable ordinary income to use it against; the rest is `loss_carryforward`, for the caller to
    bring into next year as a negative `ltcg`."""
    f, status = ctx.index, ctx.status
    people = 2 if status == "MFJ" else 1
    ltcg, coll, loss = net_capital(inc.ltcg, inc.collectibles)
    pref = max(0.0, inc.qualified_div + ltcg)
    other = max(0.0, inc.ordinary) + pref + coll  # income without Social Security
    ss = taxable_social_security(inc.social_security, other, status)
    ordinary = max(0.0, inc.ordinary + ss)
    agi = ordinary + pref + coll
    deduction = STD_DEDUCTION[status] * f
    if ctx.age >= 65:
        deduction += EXTRA_DEDUCTION_65[status] * f * people
        if 2025 <= ctx.year <= 2028 and status != "MFS":
            # each person's deduction falls by 6% of the income over the threshold (so a couple's falls by 12%)
            deduction += people * max(0.0, SENIOR_DEDUCTION - 0.06 * max(0.0, agi - SENIOR_PHASEOUT[status]))
    offset = min(loss, CAPITAL_LOSS_LIMIT[status], max(0.0, ordinary - deduction))
    agi -= offset
    # The deduction is used against ordinary income first, then gold gains, then gains taxed at 0/15/20%.
    taxable_ord = max(0.0, ordinary - offset - deduction)
    left = max(0.0, deduction - (ordinary - offset))
    coll_t = max(0.0, coll - left)
    left = max(0.0, left - coll)
    pref_t = max(0.0, pref - left)
    brackets = FED_BRACKETS[status]
    federal = _bracket_tax(taxable_ord, brackets, f)
    federal += min(_bracket_tax(taxable_ord + coll_t, brackets, f) - federal, COLLECTIBLES_MAX * coll_t)
    base = taxable_ord + coll_t
    zero_top, fifteen_top = (x * f for x in LTCG_BREAKS[status])
    federal += 0.15 * _overlap(base, base + pref_t, zero_top, fifteen_top)
    federal += 0.20 * _overlap(base, base + pref_t, fifteen_top, float("inf"))
    # investment income: a net capital loss (this year's or carried) cancels capital gains, and only the amount that
    # may be deducted from other income cancels dividends and interest; the rest waits for later gains
    capital = inc.ltcg + inc.collectibles
    nii = inc.nii - capital - CAPITAL_LOSS_LIMIT[status] if capital < -CAPITAL_LOSS_LIMIT[status] else inc.nii
    niit = NIIT_RATE * max(0.0, min(nii, agi - NIIT_THRESHOLD[status]))
    penalty = EARLY_PENALTY * max(0.0, inc.penalty_base)
    state = _state_tax(Income(inc.ordinary - offset, inc.qualified_div, ltcg, coll, inc.social_security, inc.nii,
                              inc.state_exempt, inc.state_only, inc.penalty_base), ctx, ss) if ctx.state else 0.0
    return {"federal": federal, "niit": niit, "penalty": penalty, "state": state,
            "total": federal + niit + penalty + state, "loss_carryforward": loss - offset, "taxable_social_security": ss,
            "taxable_ordinary": taxable_ord}

def _state_tax(inc: Income, ctx: TaxContext, ss_taxable: float) -> float:
    if not ctx.state:
        return 0.0
    rules = state_tax_table().get(ctx.state)
    if rules is None:
        raise ValueError(f"Unknown state code {ctx.state!r}")
    married = ctx.status == "MFJ"
    brackets = rules["mfj" if married else "single"]
    if not brackets:
        return 0.0
    deduction = rules["deduction"][1 if married else 0] * ctx.index
    if rules["gains_only"]:  # Washington: long-term capital gains only
        return _bracket_tax(max(0.0, inc.ltcg + inc.collectibles - deduction), brackets, ctx.index)
    income = (inc.ordinary - inc.state_exempt + inc.state_only + inc.qualified_div + inc.ltcg + inc.collectibles
              + (ss_taxable if ctx.state in SS_TAXING_STATES else 0.0))
    return _bracket_tax(max(0.0, income - deduction), brackets, ctx.index)

def total_tax(inc: Income, ctx: TaxContext | None) -> float:
    """Total tax for the year; ctx=None (the gross run) means no tax."""
    return 0.0 if ctx is None else tax_breakdown(inc, ctx)["total"]
