"Full client proposal typeset from completed dashboard results."

from __future__ import annotations

from datetime import date

from io import BytesIO
from math import ceil, floor, isfinite, log10
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph
from scipy.interpolate import PchipInterpolator

W, H = letter
M, BODY = 36, 540
PAPER, INK, MUTED, BLUE, RED, LINE, AMBER, GREY, RECEIPT, LIGHT_LINE, TAN, PERIOD_SHADE, GRAPH_GREY = map(colors.HexColor, (
    "#FAF8F3", "#10131A", "#6C7179", "#2A3CE0", "#E2472B", "#DDD8CC",
    "#C98A14", "#6C717B", "#FFFFFF", "#EEEAE1", "#EFEBE1", "#F0EEE7", "#94979B",
))
FONT_DIR = Path(__file__).resolve().parents[1] / "input_page" / "fonts"
SERIF, ITALIC = "InstrumentSerif", "InstrumentSerifItalic"
BODY_FONT, BOLD = "ProposalSans", "ProposalSansBold"
WINDOWS = (("1 year", "1yr"), ("3 years", "3yr"), ("5 years", "5yr"), ("10 years", "10yr"), ("Max", "max"))
# Character spacing calibrated against the matching title spans in the reference PDF.
TITLE_TRACKING = {"Futures": -.52, "Costs": -.49, "Decision": -.44}
GREEN = colors.HexColor("#28774F")
COSTS = (
    ("Capital gains tax on holdings sold", "tax_capital_gains_tax"),
    ("Roth conversion tax\n(ordinary income)", "tax_roth_conversion_tax"),
    ("Tax on money taken\nout of accounts", "tax_distribution_tax"),
    ("Early withdrawal penalty", "tax_early_withdrawal_penalty"),
    ("Exit and surrender charges", "exit_and_surrender"),
    ("Purchase fees", "purchase_fees"),
)
pdfmetrics.registerFont(TTFont(SERIF, FONT_DIR / "InstrumentSerif-Regular.ttf"))
pdfmetrics.registerFont(TTFont(ITALIC, FONT_DIR / "InstrumentSerif-Italic.ttf"))
pdfmetrics.registerFont(TTFont(BODY_FONT, FONT_DIR / "Archivo-Regular.ttf"))
pdfmetrics.registerFont(TTFont(BOLD, FONT_DIR / "Archivo-Semibold.ttf"))
pdfmetrics.registerFontFamily(BODY_FONT, normal=BODY_FONT, bold=BOLD)


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def money(value, signed=False, compact=False, trim=False):
    if not number(value):
        return "—"
    prefix = "-" if value < 0 else "+" if signed and value > 0 else ""
    value = abs(value)
    if compact and value >= 1_000_000:
        short = f"{value / 1_000_000:.2f}"
        return prefix + "$" + (short.rstrip("0").rstrip(".") if trim else short) + "M"
    if compact and value >= 1_000:
        short = f"{value / 1_000:.1f}"
        return prefix + "$" + (short.removesuffix(".0") if trim else short) + "k"
    return prefix + "$" + f"{value:,.0f}"


def pct(value):
    return f"{value:.1%}" if number(value) else "—"


def clipped(value, limit=165):
    if value is None or value == "":
        return "Unavailable"
    value = " ".join(str(value).split())
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def holding(row):
    kind = row.get("asset_class") or "Investment"
    if kind == "COMMODITY":
        return "Commodity benchmark" + (f" ({row['commodity']})" if row.get("commodity") else "")
    label = {"SP500_INDEX": "S&P 500 index", "RUSSELL2000_INDEX": "Russell 2000 index", "DJIA_INDEX": "Dow Jones index",
             "NASDAQ_INDEX": "Nasdaq index", "ETF": "ETF", "FIXED_INDEX_ANNUITY": "Fixed indexed annuity",
             "LISTED_EQUITY": "Individual stock"}.get(kind, str(kind).replace("_", " ").title())
    return f"{label} ({row['ticker']})" if row.get("ticker") else label


def terms(row):
    rates = (("Advisory", "advisory_fee"), ("Fund expenses", "expense_ratio"), ("Fixed rate", "fixed_rate"))
    return " · ".join(f"{label} {row[key]:.2%}" for label, key in rates if number(row.get(key)))


def age_rows(rows):
    return sorted((int(age), item) for age, item in (rows or {}).items() if str(age).isdigit())


def tick_step(span, intervals):
    if span <= 0:
        return 1
    target = span / intervals
    power = 10 ** floor(log10(target))
    return next(unit * power for unit in (1, 2, 2.5, 5, 10) if unit * power >= target)


def comparison_age(alternatives, fallback, *, all_scenarios=False):
    """Use the last informative common checkpoint if every option ties at the last age."""
    comparisons = []
    for item in alternatives:
        groups = ([case.get("checkpoints") for case in item.get("outcomes") or []]
                  if all_scenarios else [item.get("checkpoints")])
        comparisons.extend(dict(age_rows(group)) for group in groups if group)
    if not comparisons:
        return fallback
    shared = set.intersection(*(set(group) for group in comparisons))
    if not shared:
        return fallback
    for age in sorted(shared, reverse=True):
        if any(number(group[age].get("difference_after_tax")) and abs(group[age]["difference_after_tax"]) >= .5
               for group in comparisons):
            return age
    return max(shared)


class Proposal:
    """Render a completed dashboard snapshot on the reference's US Letter grid."""

    def __init__(self, data, output):
        self.client = data["client"]
        self.current = data["current_holdings"]
        self.option = data.get("option") or {}
        self.selected_name = self.option.get("option_name") or "Current portfolio"
        self.compare = data["comparison"]
        self.cases = {case["name"]: case for case in (self.compare.get("plain") or {}).get("scenarios", [])}
        self.base = self.cases.get("Base") or next(iter(self.cases.values()), {})
        self.history = data["historical"]
        self.series = self.history.get("series") or {}
        self.replay = data.get("switch_replay") or {}
        self.recommendation = data.get("recommendation") or {}
        self.recommended_name = self.recommendation.get("name")
        self.recommended_cases = {block["name"]: block for block in (self.compare.get("recommended") or {}).get("scenarios", [])}
        self.spending = data.get("spending") or {}
        self.scores = data.get("scores") or {}
        self.mc = self.compare.get("scenarios") or {}
        self.alternatives = [dict(item) for item in data.get("alternatives") or []]
        if not self.alternatives and self.option:
            self.alternatives = [{"name": self.selected_name, "selected": True,
                                  "charges": self.charges, "checkpoints": self.base.get("comparison"),
                                  "break_even_age": self.base.get("break_even_age"),
                                  "unpriced_costs": (self.series.get("unpriced_costs") or {}).get("PI"),
                                  "verdict": (self.compare.get("overall") or {}).get("verdict")}]
        self.selected = next((item for item in self.alternatives if item.get("selected")), {})
        self.selected_name = self.selected.get("name") or self.selected_name
        self.review_age = comparison_age(self.alternatives, 90)
        self.sensitivity_age = comparison_age(self.alternatives, self.review_age, all_scenarios=True)
        others = [item for item in self.alternatives if item is not self.selected]
        if not self.selected and others:
            self.selected = others.pop(0)
        if self.selected and not self.selected.get("outcomes") and self.cases:
            self.selected["outcomes"] = [
                {"scenario": name, "checkpoints": case.get("comparison")}
                for name, case in self.cases.items()
            ]
            self.sensitivity_age = comparison_age(self.alternatives, self.review_age, all_scenarios=True)
        other = next((item for item in others if item.get("name") == self.recommended_name), None)
        recommended_base = self.recommended_cases.get("Base") or {}
        recommended_strategy = recommended_base.get("strategy") or {}
        recommended_charges = recommended_strategy.get("day1_charges")
        self.second_receipt = other
        if self.second_receipt is None and recommended_charges:
            self.second_receipt = {"name": self.recommended_name, "charges": recommended_charges}
        if self.second_receipt is None:
            self.second_receipt = next(iter(others), None)
        self.rows_per_holdings_page = 6
        self.extra_holdings = self.current[self.rows_per_holdings_page:]
        self.extra_receipts = [item for item in others if item is not self.second_receipt]
        self.page_count = 5
        self.page_number = 0
        self.c = Canvas(output, pagesize=letter, invariant=True)
        self.c.setTitle("Client investment transition proposal")

    @property
    def charges(self):
        strategy = (self.base.get("strategies") or {}).get("PI") or {}
        return strategy.get("day1_charges") or self.series.get("commodity_day1_charges") or {}

    def strategy(self, case, key):
        if key in ("CI", "PI"):
            return (case.get("strategies") or {}).get(key) or {}
        if self.recommended_name and self.recommended_name == self.selected_name:
            return self.strategy(case, "PI")
        recommended = (self.recommended_cases.get(case.get("name")) or {}).get("strategy")
        if recommended:
            return recommended
        verdict = self.recommendation.get("verdict")
        if verdict == "Keep":
            return self.strategy(case, "CI")
        return {}

    def levels(self, case, key, field="after_tax_wealth"):
        return [(age, value[field]) for age, value in age_rows(self.strategy(case, key).get("ages"))
                if number(value.get(field))]

    def text(self, value, x, y, size=8, font=BODY_FONT, ink=INK, align="left", width=None, tracking=0):
        value = "—" if value is None else " ".join(str(value).split())
        if width:
            original_size = size
            while size > max(5.5, original_size * .77) and pdfmetrics.stringWidth(value, font, size) > width:
                size -= .25
            if pdfmetrics.stringWidth(value, font, size) > width:
                while value and pdfmetrics.stringWidth(value + "…", font, size) > width:
                    value = value[:-1]
                value += "…"
        self.c.setFillColor(ink)
        self.c.setFont(font, size)
        {"left": self.c.drawString, "right": self.c.drawRightString, "center": self.c.drawCentredString}[align](
            x, H - y, value, charSpace=tracking)

    def paragraph(self, value, x, y, width, size=7.4, *, font=BODY_FONT, ink=INK, lines=4):
        if not value:
            return y
        style = ParagraphStyle("report", fontName=font, fontSize=size, leading=size * 1.27,
                               textColor=ink, splitLongWords=True)
        p = Paragraph(escape(clipped(value, 1000)), style)
        _, height = p.wrap(width, H)
        if height > style.leading * lines:
            parts = p.split(width, style.leading * lines)
            if not parts:
                return y
            p = parts[0]
            _, height = p.wrap(width, H)
        p.drawOn(self.c, x, H - y - height)
        return y + height

    def rect(self, x, y, width, height, fill, stroke=None):
        self.c.setFillColor(fill)
        if stroke:
            self.c.setStrokeColor(stroke)
            self.c.setLineWidth(.6)
        self.c.rect(x, H - y - height, width, height, fill=1, stroke=bool(stroke))

    def line(self, x, y, xx, yy=None, ink=LINE, weight=.55, dash=()):
        self.c.setStrokeColor(ink)
        self.c.setLineWidth(weight)
        self.c.setDash(dash)
        self.c.line(x, H - y, xx, H - (y if yy is None else yy))
        self.c.setDash()

    def dot(self, x, y, radius, ink, *, stroke=None, weight=.8):
        self.c.setFillColor(ink)
        if stroke:
            self.c.setStrokeColor(stroke)
            self.c.setLineWidth(weight)
        self.c.circle(x, H - y, radius, fill=1, stroke=bool(stroke))

    def trace(self, points, ink, weight, dash=()):
        if len(points) < 2:
            return
        path = self.c.beginPath()
        path.moveTo(points[0][0], H - points[0][1])
        for x, y in points[1:]:
            path.lineTo(x, H - y)
        self.c.saveState()
        self.c.setStrokeColor(ink)
        self.c.setLineWidth(weight)
        self.c.setLineCap(1)
        self.c.setLineJoin(1)
        self.c.setDash(dash)
        self.c.drawPath(path)
        self.c.restoreState()

    def heading(self, value, x, y):
        self.text(value, x, y, 9.0, BOLD)

    def page(self, section, title=None):
        self.page_number += 1
        self.rect(0, 0, W, H, PAPER)
        front = section in ("Verdict", "Holdings")
        self.text("Transition review", M, 33 if front else 29.25, 11 if front else 10.5, ITALIC, tracking=-.04)
        self.text(section, 263 if front else W / 2, 34.5 if front else 29.25, 7 if front else 6.7,
                  BOLD, align="center")
        name = self.client.get("persona_name") or "Client"
        ref = self.client.get("persona_id")
        who = f"{name}, ref {ref}" if ref and ref != name else name
        self.text(who, 576, 34.5 if front else 29.25, 7 if front else 6.7, align="right", width=229)
        self.line(M, 41.25 if front else 38.25, 576, ink=INK, weight=.9)
        self.line(M, 753, 576)
        self.text("Historical results and simulations are evidence for a decision. Amounts are nominal unless marked.", M, 771, 6.1, ink=MUTED)
        suffix = f" of {self.page_count}"
        self.text(suffix, 576, 770, 6, ink=MUTED, align="right")
        self.text(self.page_number, 576 - pdfmetrics.stringWidth(suffix, BODY_FONT, 6), 771, 12, ITALIC, align="right")
        if title:
            self.text(title, M, 73.5, 28.5, SERIF, width=BODY, tracking=TITLE_TRACKING.get(section, -.2))

    def table(self, x, y, widths, headers, rows, *, row_height=14, size=7):
        for i, (width, label) in enumerate(zip(widths, headers)):
            self.text(label, x + sum(widths[:i]) + 4, y + row_height - 4, size, BOLD, width=width - 8)
        for n, row in enumerate(rows, 1):
            top = y + n * row_height
            self.line(x, top, x + sum(widths))
            for i, (width, value) in enumerate(zip(widths, row)):
                self.text(value, x + sum(widths[:i]) + 4, top + row_height - 4,
                          size, BOLD if i == 0 else BODY_FONT, width=width - 8)
        self.line(x, y + (len(rows) + 1) * row_height, x + sum(widths))

    def legend(self, x, y, entries):
        for name, ink in entries:
            self.line(x, y - 2, x + 10, ink=ink, weight=1.3)
            self.text(name, x + 13, y, 6.4, ink=MUTED)
            x += 25 + pdfmetrics.stringWidth(name, BODY_FONT, 6.4)

    def graph(self, x, y, width, height, series, *, scenario_labels=None, retire=None,
              social_security=None, cover=False, labels=False):
        symmetric = scenario_labels is not None
        visible = [(points, ink, dash) for points, ink, dash in series if points]
        if not visible:
            self.paragraph("No comparable values were returned for this view.", x + 2, y + 9, width - 5, ink=MUTED)
            return
        pairs = [pair for points, _, _ in visible for pair in points]
        lo, hi = ((-.5, len(scenario_labels) - .5) if symmetric else
                  (min(p[0] for p in pairs), max(p[0] for p in pairs)))
        low, high = min(0, *(p[1] for p in pairs)), max(0, *(p[1] for p in pairs))
        step = tick_step(high - low, 3 if cover else 4)
        low, high = floor(low / step) * step, ceil(high / step) * step
        if symmetric and low == high:
            low, high = -step, step
        ticks = [low + i * step for i in range(round((high - low) / step) + 1)]
        plot_left = x + (34 if cover or symmetric else 29.25)
        plot_right = x + width - (10 if cover else 11 if not symmetric else 15)
        plot_top, plot_bottom = y + (10 if cover else 5), y + height - (18 if cover else 14)
        dx = lambda v: plot_left + (plot_right - plot_left) * ((v - lo) / (hi - lo or 1))
        dy = lambda v: plot_bottom - (plot_bottom - plot_top) * ((v - low) / (high - low or 1))
        if cover and number(retire) and lo <= retire < hi:
            self.rect(dx(retire), plot_top, plot_right - dx(retire), plot_bottom - plot_top, PERIOD_SHADE)
        for tick in ticks:
            yy = dy(tick)
            self.line(plot_left, yy, plot_right, ink=INK if not tick and symmetric else LINE, weight=.6)
            self.text(money(tick, compact=True, trim=True), plot_left - 4, yy + 2.5,
                      6.0 if cover else 5.3, ink=MUTED, align="right")
        ages = list(range(len(scenario_labels))) if symmetric else sorted({p[0] for p in pairs})
        if len(ages) > 5:
            ages = [ages[round(i * (len(ages) - 1) / 4)] for i in range(5)]
        for val in ages:
            self.text(scenario_labels[val] if symmetric else f"{val:g}", dx(val), y + height - 6, 6.0 if cover else 5.5,
                      ink=MUTED, align="center")
        if number(retire) and lo <= retire < hi:
            if not cover:
                self.line(dx(retire), plot_top, dx(retire), plot_bottom, GRAPH_GREY, dash=(1.5, 2))
            self.text("retire, withdrawals begin" if cover else "Retire", dx(retire) + 3,
                      plot_top + 8, 5.8 if cover else 5.4, ink=MUTED)
        if cover and number(social_security) and lo < social_security < hi:
            ss = dx(social_security)
            self.line(ss, plot_top, ss, plot_bottom, GRAPH_GREY, weight=.6, dash=(1.5, 2))
            self.text("Social Security", ss + 3, plot_top + 17, 5.8, ink=MUTED)
        for points, color, dash in visible:
            if symmetric:
                index = series.index((points, color, dash))
                offset = (index - (len(series) - 1) / 2) * 5
                for (previous, a), (following, b) in zip(points, points[1:]):
                    if following == previous + 1:
                        self.trace([(dx(previous) + offset, dy(a)), (dx(following) + offset, dy(b))],
                                   color, 1.3, (3, 2))
                for scenario, gap in points:
                    xx = dx(scenario) + offset
                    self.dot(xx, dy(gap), 3.4, color, stroke=PAPER, weight=.6)
                last, gap = points[-1]
                self.text(index + 1, dx(last) + offset + 6, dy(gap) + 2.6, 7.1, ITALIC, color)
                continue
            weight = (2.2 if color in (AMBER, RED) else 1.1 if color == GRAPH_GREY else 1.3) if cover else (
                2.49 if color == BLUE else 1.35)
            samples = points
            if cover and len(points) > 2:
                curve = PchipInterpolator([v for v, _ in points], [v for _, v in points])
                start, end = points[0][0], points[-1][0]
                ages_for_curve = [start + (end - start) * i / 160 for i in range(161)]
                samples = list(zip(ages_for_curve, curve(ages_for_curve)))
            self.trace([(dx(a), dy(val)) for a, val in samples], color, weight, dash)
            if labels and color in (AMBER, RED):
                for a, val in points:
                    self.dot(dx(a), dy(val), 2.3, PAPER, stroke=color, weight=1.1)
                    self.text(money(val, compact=True, trim=True), dx(a), dy(val) + 11, 6, BOLD, color, "center")
            elif len(points) == 1:
                self.dot(dx(points[0][0]), dy(points[0][1]), 2, color)

    @staticmethod
    def pick(items, limit):
        result = items[:limit]
        selected = next((item for item in items if item.get("selected")), None)
        return [*result[:-1], selected] if selected and selected not in result else result

    @staticmethod
    def checkpoint(item, age):
        return ((item.get("checkpoints") or {}).get(str(age)) or {}).get("difference_after_tax")

    def scenario_gap_points(self, choices):
        """Keep distinct scenarios distinct even when their stock assumptions match."""
        names = list(dict.fromkeys(block["scenario"] for item in choices
                                   for block in item.get("outcomes") or [] if block.get("scenario")))
        names.sort(key=lambda name: (("Bear", "Base", "Bull").index(name)
                                    if name in ("Bear", "Base", "Bull") else 3))
        positions = {name: i for i, name in enumerate(names)}
        points = [sorted((positions[block["scenario"]], gap) for block in item.get("outcomes") or []
                         if block.get("scenario") in positions and
                         number(gap := self.checkpoint(block, self.sensitivity_age))) for item in choices]
        return names, points

    def series_for(self, case, proposal_color=AMBER):
        current, proposal, recommended = (self.levels(case, key) for key in ("CI", "PI", "REC"))
        return [(current, GRAPH_GREY, ()), (recommended, BLUE, ()),
                (proposal, proposal_color, (4, 2.5) if proposal_color == AMBER else ())]

    def cover_decoration(self):
        for points, ink, weight in (
            (((0, 40), (40, 30, 70, 34, 100, 22), (130, 10, 160, 30, 230, 4)), "#B9BCF0", 1.4),
            (((0, 50), (50, 46, 90, 50, 130, 40), (170, 30, 190, 36, 230, 30)), "#EFC48A", 1),
        ):
            path = self.c.beginPath()
            path.moveTo(346 + points[0][0], H - 46 - points[0][1])
            for ax, ay, bx, by, cx, cy in points[1:]:
                path.curveTo(346 + ax, H - 46 - ay, 346 + bx, H - 46 - by, 346 + cx, H - 46 - cy)
            self.c.setStrokeColor(colors.HexColor(ink))
            self.c.setLineWidth(weight)
            self.c.drawPath(path)

    def cover(self):
        self.page("Verdict")
        self.cover_decoration()
        who = self.client.get("persona_name") or self.client.get("persona_id") or "the client"
        verdict = self.recommendation.get("verdict") or (self.compare.get("overall") or {}).get("verdict")
        comparable = [(gap, item) for item in self.alternatives
                      if number(gap := self.checkpoint(item, self.review_age))]
        best_gap, best = max(comparable, key=lambda pair: pair[0], default=(None, {}))
        keep = verdict in ("Keep", "Leans keep")
        advantage = -best_gap if keep and len(comparable) == len(self.alternatives) and number(best_gap) and best_gap < 0 else None
        self.text(f"Prepared for {who}", M, 59, 7, ink=MUTED, width=432)
        title = {"Switch": "Consider the switch,", "Keep": "Keep the current plan,"}.get(verdict, "Review the proposal,")
        self.text(title, M, 97.5, 38, SERIF, width=BODY, tracking=-.2)
        self.text("The current portfolio does better." if advantage else "after counting every cost.",
                  M, 135, 38, ITALIC, GREEN if advantage else BLUE, width=BODY, tracking=-.2)
        intro = self.recommendation.get("headline") or self.compare.get("error")
        if not intro:
            intro = f"Dashboard comparison for {self.selected_name}."
        self.paragraph(intro, M, 151, BODY, 9.2, lines=2)
        self.text(f"Selected for this report: {self.selected_name}", M, 178, 7.4, BOLD, width=BODY)
        if self.compare.get("error") or self.compare.get("recommended_error") or self.history.get("error") or self.recommendation.get("error"):
            self.text("Partial analysis · see Futures, Costs and Decision for unavailable results.",
                      M, 188, 7, BOLD, RED)
        self.heading(f"What each choice does to your wealth at age {self.review_age}", M, 200)
        self.text("Base case · after tax · versus current, except where noted", 354, 200, 6.8, ink=MUTED, width=222)
        rows = self.pick(self.alternatives, 4 if advantage else 5)
        if advantage:
            rows = [{"name": "Keep the current portfolio", "advantage": True}, *rows]
        values = [advantage if item.get("advantage") else self.checkpoint(item, self.review_age) for item in rows]
        bound = max([1, *(abs(v) for v in values if number(v))])
        axis = 444
        if any(map(number, values)):
            for k in range(-2, 3):
                xx = axis + 50.5 * k
                self.line(xx, 211, xx, 350, INK if k == 0 else LINE, dash=() if k == 0 else (1, 2))
                self.text(money(bound * k / 2, signed=True, compact=True), xx, 362, 5.9, ink=MUTED, align="center")
        if not rows:
            self.paragraph("No proposed transitions were included in the analysis.", M, 218, 275)
        for i, (item, value) in enumerate(zip(rows, values)):
            yy = 220 + i * 27
            if item.get("selected"):
                self.rect(M, yy - 6, BODY, 25, TAN)
            self.text(i + 1, M + 5, yy + 12, 15, ITALIC, BLUE)
            self.text(item.get("name"), M + 23, yy + 4, 8, BOLD, width=265)
            self.text(f"Keep {money(advantage)} more than {best.get('name')}" if item.get("advantage") else
                      "Day-one cost " + money((item.get("charges") or {}).get("total")), M + 23, yy + 14, 6.5, ink=MUTED, width=260)
            if number(value):
                length = 101 * abs(value) / bound
                color = GREEN if value > 0 else RED if value < 0 else MUTED
                self.rect(axis if value >= 0 else axis - length, yy, length, 8, color)
                label_x = axis + (length + 5 if value >= 0 else -length - 5)
                self.text(money(value, signed=True, compact=True), label_x, yy + 7, 7, BOLD, color,
                          "left" if value >= 0 else "right")
            else:
                self.text("Unavailable", axis + 7, yy + 7, 7, ink=MUTED)
        selected_spending = next((item for item in self.spending.get("portfolios", [])
                                  if item.get("name") == self.selected_name and not item.get("variant")), {})
        base_mc = self.mc.get("Base") or {}
        be = self.base.get("break_even_age")
        metrics = [
            ("Cost to make the move", money(self.charges.get("total")), "Selected proposal"),
            ("Money lasts to " + str(self.spending.get("last_age") or 90), pct(base_mc.get("prob_lasts")),
             "Today " + pct(base_mc.get("current"))),
            ("Spending the model can sustain", money(selected_spending.get("sustainable_need_today"), compact=True),
             "Annual spending in today's dollars"),
            ("Recovers its cost", f"by age {be:g}" if number(be) else "—", "Base case · after-tax wealth"),
        ]
        self.line(M, 371, 576, ink=INK)
        self.line(M, 430, 576, ink=INK)
        for i, (label, value, note) in enumerate(metrics):
            x = M + i * 135
            if i:
                self.line(x - 4, 371, x - 4, 430)
            self.text(label, x + 2, 384, 6.6, ink=MUTED, width=126)
            self.text(value, x + 2, 403, 20, SERIF, width=126)
            self.text(note, x + 2, 421, 6.3, ink=MUTED, width=126)
        best_chart = False
        if keep and best:
            path = [(age, value) for age, value in age_rows(best.get("base_after_tax_path")) if number(value)]
            if not path and best.get("name") == self.selected_name:
                path = self.levels(self.base, "PI")
            if not path and best.get("name") == self.other.get("name"):
                case = next((case for case in self.other.get("scenarios") or [] if case.get("name") == "Base"), {})
                path = [(age, row["after_tax_wealth"]) for age, row in age_rows((case.get("strategy") or {}).get("ages"))
                        if number(row.get("after_tax_wealth"))]
            if path:
                self.heading("Current portfolio vs. best proposal", M, 447)
                self.legend(M, 462, (("Current portfolio", GREEN), (clipped(best.get("name"), 55), AMBER)))
                self.graph(M, 466, 372, 168, [(self.levels(self.base, "CI"), GREEN, ()), (path, AMBER, (4, 2.5))],
                           retire=self.client.get("retirement_age"), cover=True)
                best_chart = True
        if not best_chart:
            self.heading("Your money under the proposal", M, 447)
            proposal_color = RED if verdict != "Switch" else AMBER
            self.legend(M, 462, (("Advisor proposal", proposal_color), ("Today's portfolio", GRAPH_GREY), ("Recommended mix", BLUE)))
            self.graph(M, 466, 372, 168, self.series_for(self.base, proposal_color),
                       retire=self.client.get("retirement_age"),
                       social_security=self.client.get("social_security_start_age"), cover=True, labels=True)
        self.heading("Best proposal vs. current" if best_chart else "Proposal against today", 425, 447)
        ages = (self.strategy(self.base, "CI").get("ages") or {})
        gap = dict(age_rows(best.get("checkpoints") if best_chart else self.base.get("comparison")))
        comparison_rows = [(age, money(v.get("after_tax_wealth"), compact=True),
                            money(gap.get(age, {}).get("difference_after_tax"), signed=True, compact=True))
                           for age, v in age_rows(ages)[-5:]]
        if comparison_rows:
            self.table(425, 455, [27, 58, 66], ["Age", "Today", "Proposal gap"], comparison_rows, size=6.5)
        else:
            self.paragraph("No after-tax checkpoints were returned.", 425, 455, 151, 7, ink=MUTED)
        self.text("Base case, after-tax wealth at dashboard checkpoints.", M, 647, 6.5, ITALIC, MUTED)
        self.line(M, 669, 576)
        warnings = self.recommendation.get("warnings") or self.selected.get("unpriced_costs") or []
        note = warnings[0] if warnings else next(iter(self.recommendation.get("reasons") or []), intro)
        self.paragraph(note, M, 677, BODY, 12, font=SERIF, ink=RED if warnings else INK, lines=2)
        self.line(M, 720, 576, ink=INK)
        self.text("Inside", M, 739, 15, ITALIC, MUTED)
        for i, label in enumerate(("Holdings", "Futures", "Costs", "Decision"), 2):
            x = 93 + (i - 2) * 122
            self.text(i, x, 740, 13, ITALIC, BLUE)
            self.text(label, x + 12, 738, 7.2, BOLD)

    def holding_cards(self, holdings, top):
        proposed = {row.get("replaces"): row for row in self.option.get("holdings") or [] if row.get("replaces")}
        current_scores = {row.get("id"): row for row in (self.scores.get("current") or {}).get("assets", [])}
        option_score = (self.scores.get("options") or {}).get(self.selected_name) or {}
        proposed_scores = {row.get("id"): row for row in option_score.get("assets", [])}
        histories = {(row.get("sleeve_id"), row.get("strategy")): row.get("chart") or []
                     for row in self.history.get("holdings") or []}
        for i, row in enumerate(holdings):
            x, y = M + i % 3 * 182, top + i // 3 * 122
            candidate = proposed.get(row.get("holding_id"))
            score_row = current_scores.get(row.get("holding_id")) or {}
            score = score_row.get("score")
            after = (proposed_scores.get(row.get("holding_id")) or {}).get("score")
            differs = candidate and any(candidate.get(key) != row.get(key) for key in ("asset_class", "ticker", "advisory_fee", "expense_ratio", "fixed_rate"))
            self.rect(x, y, 176, 116, TAN, INK if differs else None)
            self.text(holding(row), x + 7, y + 13, 7.4, BOLD, width=136)
            if number(score):
                self.text(f"{score:.0f}", x + 168, y + 16, 17, SERIF, align="right")
                self.line(x + 9, y + 39, x + 72, ink=LINE, weight=1.6)
                self.dot(x + 9 + 63 * max(0, min(100, score)) / 100, y + 39, 2.2, INK)
                if number(after) and abs(after - score) >= .05:
                    self.dot(x + 9 + 63 * max(0, min(100, after)) / 100, y + 39, 2,
                             PAPER, stroke=RED)
            details = " · ".join(filter(None, (money(row.get("current_market_value")), terms(row))))
            self.text(details, x + 7, y + 21, 5.6, ink=MUTED, width=161)
            self.holding_sparkline(x + 85, y + 25, histories.get((row.get("holding_id"), "CI"), []),
                                   histories.get((row.get("holding_id"), "PI"), []))
            parts = score_row.get("points") or {}
            value_line = " · ".join(f"{name} {parts[key]:.0f}" for name, key in
                                    (("return", "return"), ("risk", "risk"), ("cost", "cost"), ("access", "access"))
                                    if number(parts.get(key)))
            self.text(value_line, x + 7, y + 56, 5.2, ink=MUTED, width=162)
            self.line(x + 7, y + 61, x + 169)
            if candidate:
                self.paragraph(f"As proposed · {holding(candidate)} · {money(candidate.get('proposed_value'))}",
                               x + 7, y + 66, 162, 7.2, lines=2)
                self.paragraph(terms(candidate), x + 7, y + 87, 162, 6.3, lines=2)
            else:
                self.text("No matched proposed trade in this option.", x + 7, y + 77, 7, ink=MUTED)

    def holding_sparkline(self, x, y, current, proposed):
        paths = [(path, color, dash) for path, color, dash in
                 ((current, INK, ()), (proposed, RED, (2, 1))) if len(path) > 1]
        if not paths:
            return
        dates, balances = zip(*(point for path, _, _ in paths for point in path))
        left, right = (date.fromisoformat(day).toordinal() for day in (min(dates), max(dates)))
        low, high = min(balances), max(balances)
        self.line(x, y + 25, x + 83, ink=LINE, weight=.45)
        for i, (path, color, dash) in enumerate(paths):
            if color == RED and proposed == current:
                continue
            self.trace([(x + 60 * (date.fromisoformat(day).toordinal() - left) / (right - left or 1),
                         y + 23 - 20 * (value - low) / (high - low or 1)) for day, value in path],
                       color, .9, dash)
            self.text(money(path[-1][1], compact=True, trim=True), x + 65, y + 8 + i * 9, 4.6, ink=color, width=25)

    def holdings(self):
        self.page("Holdings")
        heading = "Holding by holding, "
        self.text(heading, M, 63, 20, SERIF, tracking=-.2)
        self.text("and how we built the mix", 170.37, 63, 20, ITALIC, BLUE, tracking=-.2)
        facts = [
            ("Age today", self.client.get("current_age")), ("Retire at", self.client.get("retirement_age")),
            ("Annual spending", money(self.client.get("annual_income_need"))),
            ("Social Security", money(self.client.get("social_security_income"))),
            ("State", self.client.get("state_code")), ("Inflation", pct(self.client.get("inflation_assumption")))]
        for i, (label, value) in enumerate(facts):
            x = M + i * 90
            self.text(f"{label} {value}" if value is not None else f"{label} —",
                      x, 79.5, 6.2, BOLD, width=86)
        self.line(M, 70, 576, ink=INK)
        self.line(M, 85.5, 576)
        self.text("Yearly fees, by holding", M, 96.75, 7.2, BOLD)
        self.holding_fee_bars()
        self.text("Break-even, by proposal", 221, 96.75, 7.2, BOLD)
        self.table(221, 110, [132, 38], ["Proposal", "Base age"],
                   [(item.get("name"), item.get("break_even_age")) for item in self.pick(self.alternatives, 5)],
                   row_height=11, size=6.2)
        self.text("Portfolio score, 0 to 100", 405, 96.75, 7.2, BOLD)
        ranking = self.scores.get("ranking") or []
        score_data = self.scores.get("options") or {}
        for i, name in enumerate(ranking[:5]):
            row = score_data.get(name, self.scores.get("current")) or {}
            score = row.get("score")
            y = 123 + i * 15
            self.text(name, 405, y, 6.5, width=80)
            if number(score):
                self.line(490, y - 2, 553, ink=LINE)
                band = row.get("score_range") or []
                if len(band) == 2 and all(number(n) for n in band):
                    self.line(490 + .63 * band[0], y - 2, 490 + .63 * band[1], ink=GRAPH_GREY, weight=1.6)
                self.dot(490 + .63 * score, y - 2, 2.15, BLUE)
                self.text(f"{score:.1f}", 576, y, 7.8, BOLD, BLUE, "right")
        if not ranking:
            self.paragraph("No portfolio scores were supplied.", 405, 108, 171, ink=MUTED)
        self.line(M, 211, 576)
        self.text("How the portfolio score is built", M, 221.25, 7.2, BOLD)
        self.text("How a holding score is built", 314, 221.25, 7.2, BOLD)
        self.paragraph("The dashboard blends holding-level and simulation scores. The simulated component uses after-tax wealth, "
                       "spending sustainability, and liquidity across the tested market paths.", M, 229, 250, 6.1, lines=6)
        self.paragraph("The holding score reflects modeled return and downside risk, ongoing costs, access, transition costs, "
                       "and concentration. The score and its component points come from the dashboard.", 314, 229, 262, 6.1, lines=6)
        self.line(M, 277, 576)
        self.text("The case for each holding", M, 289.5, 8.2, BOLD)
        self.text("Dot: holding score. Line: historical holding value. Dashed red: as proposed.",
                  151, 289.5, 6.0, ink=MUTED)
        self.holding_cards(self.current[:self.rows_per_holdings_page], 294)
        if self.extra_holdings:
            self.text(f"{len(self.extra_holdings)} additional holdings included in the portfolio totals. See dashboard for details.",
                      M, 533, 6.2, ink=MUTED)
        self.line(M, 538, 576, ink=INK)
        self.text("How we arrived at the recommended mix", M, 550.5, 8.2, BOLD)
        options = self.pick(self.alternatives, 5)
        self.table(M, 559, [267, 97, 82, 94], ["Proposal", "Day-one cost", "Dashboard verdict", f"Gap at {self.review_age}"],
                   [(item.get("name"), money((item.get("charges") or {}).get("total")), item.get("verdict"),
                     money(self.checkpoint(item, self.review_age), signed=True, compact=True)) for item in options],
                   row_height=10, size=6.4)
        additions = [row for row in self.option.get("holdings") or [] if not row.get("replaces") and number(row.get("proposed_value"))]
        note_y = 628
        if additions:
            note_y = self.paragraph("New holdings: " + " · ".join(
                f"{holding(row)} {money(row['proposed_value'])}" for row in additions), M, note_y, BODY, lines=2) + 7
        if self.cases:
            self.heading(f"How the selected proposal fares at age {self.review_age}", M, note_y + 3)
            self.table(M, note_y + 10, [97, 127, 127, 189],
                       ["Scenario", "Today", "As proposed", "Gap after tax"],
                       [(name, money(dict(self.levels(case, "CI")).get(self.review_age), compact=True),
                         money(dict(self.levels(case, "PI")).get(self.review_age), compact=True),
                         money(self.checkpoint({"checkpoints": case.get("comparison")}, self.review_age),
                               signed=True, compact=True)) for name, case in self.cases.items()],
                       row_height=13, size=6.6)
        else:
            self.paragraph(self.compare.get("error"), M, note_y, BODY, 8, ink=MUTED, lines=4)

    def holding_fee_bars(self):
        def annual_fee(row, amount_key):
            rates = [row.get(key) for key in ("expense_ratio", "advisory_fee")]
            amount = row.get(amount_key)
            return amount * sum(r for r in rates if number(r)) if number(amount) and any(map(number, rates)) else None

        proposed = {row.get("replaces"): row for row in self.option.get("holdings") or [] if row.get("replaces")}
        rows = [(holding(h), annual_fee(h, "current_market_value"),
                 annual_fee(proposed.get(h.get("holding_id"), {}), "proposed_value"))
                for h in self.current[:6]]
        cap = max([1, *(fee for _, a, b in rows for fee in (a, b) if number(fee))])
        self.text("Grey: today. Red outline: as proposed.", M, 106.5, 5.8, ink=MUTED)
        for i, (label, current, after) in enumerate(rows):
            y = 122.25 + i * 11
            self.text(label, M, y, 6.2, width=73)
            if number(current):
                self.rect(111, y - 4.6, current / cap * 48, 5, GRAPH_GREY)
            if number(after) and after != current:
                self.rect(111, y - 4.6, after / cap * 48, 5, PAPER, RED)
            value = money(current) if not number(after) or after == current else f"{money(current)} / {money(after)}"
            self.text(value, 164, y, 5.8, ink=MUTED, width=47)

    def futures(self):
        self.page("Futures", "Three futures, three portfolios")
        if not self.cases and not self.mc:
            self.heading("Forward comparison unavailable", M, 106)
            self.paragraph(self.compare.get("error") or
                           "This analysis did not return scenario projections or spending simulations.",
                           M, 117, BODY, 8.1, lines=5)
            return
        self.paragraph("Bear, Base and Bull use the dashboard’s market and inflation assumptions. Charts and checkpoint tables show after-tax wealth.",
                       M, 84, BODY, 8.1, lines=2)
        self.legend(M, 111, (("Today's portfolio", GREY), ("As proposed", AMBER), ("Recommended", BLUE)))
        all_cases = [(name, self.cases.get(name) or {}) for name in ("Bear", "Base", "Bull")]
        for i, (name, case) in enumerate(all_cases):
            x = M + i * 184.8
            self.line(x, 134, x + 172, ink=INK, weight=.8)
            self.text(name, x, 151.5, 15.8, SERIF)
            if not case:
                self.paragraph("Projection unavailable for this scenario.", x, 162, 172, 7, ink=MUTED)
                continue
            rate = (case.get("rates") or {}).get("EQUITY")
            self.text(f"Stocks {pct(rate)} a year · inflation {pct(case.get('inflation'))}", x, 161, 6, ink=MUTED)
            self.graph(x, 169, 172, 123, self.series_for(case), retire=self.client.get("retirement_age"))
            lookup = [dict(self.levels(case, key)) for key in ("CI", "PI", "REC")]
            ages = sorted({age for balances in lookup for age in balances})[-5:]
            self.table(x, 295, [24, 49, 49, 52], ["Age", "Today", "Proposal", "Recommended"],
                       [(age, *(money(b.get(age), compact=True, trim=True) for b in lookup)) for age in ages],
                       row_height=12, size=5.9)
        bear = all_cases[0][1]
        shortfalls = [(label, age) for key, label in (("CI", "today"), ("PI", "as proposed"), ("REC", "recommended"))
                      if number(age := self.shortfall(bear, key))]
        if shortfalls:
            self.text("In a bear market, modeled spending falls short", M, 380.25, 12, ITALIC, RED)
            self.text(" · ".join(f"{label} at age {age}" for label, age in shortfalls), M, 396, 8, width=BODY)
        self.line(M, 410, 576, ink=INK)
        self.draw_spending_probabilities(all_cases)
        self.line(M, 583, 576)
        if not self.cases:
            return
        self.heading("When does each option pull ahead?", M, 597.75)
        self.pull_ahead_timeline(all_cases)
        self.heading("When spending first falls short", 341, 597.75)
        self.table(341, 608, [54, 51, 57, 73], ["Future", "Today", "Proposal", "Recommended"],
                   [(name, *(self.shortfall(case, key) for key in ("CI", "PI", "REC"))) for name, case in all_cases if case],
                   size=6.3)
        detail = self.compare.get("error")
        if not detail and self.recommended_name and self.recommended_name == self.selected_name:
            detail = "The proposal and recommendation are the same portfolio, so their lines overlap."
        elif not detail and not any(self.strategy(case, "REC") for _, case in all_cases):
            detail = self.compare.get("recommended_error") or "No separate forward results were returned for the recommended portfolio."
        self.paragraph(detail, M, 711, BODY, 7, ink=MUTED, lines=3)

    def pull_ahead_timeline(self, cases):
        rows = [(name, case) for name, case in cases if case]
        ages = sorted({age for _, case in rows for age, _ in self.levels(case, "CI")})
        if len(ages) < 2:
            self.paragraph("Timeline unavailable for the recorded checkpoints.", M, 609, 276, 7, ink=MUTED)
            return
        left, right = 121, 310
        def position(age):
            return left + (right - left) * (age - ages[0]) / (ages[-1] - ages[0])
        for age in ages[-5:]:
            self.text(age, position(age), 611, 5.8, ink=MUTED, align="center")
        for i, (name, case) in enumerate(rows):
            top = 623 + i * 28
            self.text(name, M, top + 5, 7, BOLD)
            for yy, label, color, recommended in ((top, "Recommended", BLUE, True),
                                                   (top + 11, "As proposed", AMBER, False)):
                self.dot(72, yy, 1.85, color)
                self.text(label, 77, yy + 2, 5.7)
                self.line(left, yy, right, ink=LINE, weight=1.1)
                age = self.pull_ahead(case, recommended=recommended)
                if number(age) and ages[0] <= age <= ages[-1]:
                    xx = position(age)
                    self.line(xx, yy, right, ink=color, weight=1.15)
                    self.dot(xx, yy, 2.5, color)
                else:
                    self.text(age, right, yy - 1.8, 5.4, ink=MUTED, align="right")

    def draw_spending_probabilities(self, all_cases):
        def probabilities(name):
            block = self.mc.get(name) or {}
            recommended = (self.recommended_cases.get(name) or {}).get("prob_lasts")
            if self.recommended_name and self.recommended_name == self.selected_name:
                recommended = block.get("prob_lasts")
            elif not number(recommended) and self.recommendation.get("verdict") == "Keep":
                recommended = block.get("current")
            return block.get("current"), block.get("prob_lasts"), recommended

        rows = [(name, probabilities(name)) for name, _ in all_cases]
        rows = [(name, values) for name, values in rows if any(number(v) for v in values)]
        if not rows:
            self.heading("Spending simulations unavailable", M, 426)
            self.paragraph(self.compare.get("error") or "This analysis did not include simulated spending probabilities.",
                           M, 437, BODY, 8, ink=MUTED, lines=4)
            return
        self.heading("Out of 100 possible futures, how many keep paying?", M, 426)
        dot_name, dot_values = next((row for row in rows if row[0] == "Base"), rows[0])
        self.text(f"{dot_name} scenario · scaled from the dashboard simulations", M, 439, 6.6, ink=MUTED)
        recommended_label = self.recommended_name or (
            "Current portfolio" if self.recommendation.get("verdict") == "Keep" else "Unavailable")
        self.text(f"As proposed: {self.selected_name}", M, 449, 5.8, ink=MUTED, width=173)
        self.text(f"Recommended: {recommended_label}", 217, 449, 5.8, ink=MUTED, width=145)
        if self.recommended_cases and not any(item.get("name") == self.recommended_name for item in self.alternatives):
            self.text("Generated recommendation simulated separately.", 366, 443, 6.2, ink=MUTED)
        for i, (label, value, color) in enumerate(zip(("Today's portfolio", "As proposed", "Recommended"),
                dot_values, (GREY, AMBER, BLUE))):
            x = M + i * 114
            self.text(label, x, 458, 7, BOLD)
            if number(value) and 0 <= value <= 1:
                for j in range(100):
                    filled = j < round(100 * value)
                    self.dot(x + 3 + j % 10 * 7.6, 472 + j // 10 * 7.6, 2.75,
                             color if filled else PAPER, stroke=None if filled else LINE, weight=.45)
            else:
                self.paragraph("No simulation result for this portfolio.", x, 473, 97, 7, ink=MUTED)
            self.text(pct(value) if number(value) else "Unavailable", x, 571.5, 11.2, SERIF, color)
        self.table(366, 450, [43, 49, 57, 61], ["Future", "Today", "Proposal", "Recommended"],
                   [(name, *(pct(v) if number(v) else "Unavailable" for v in values)) for name, values in rows],
                   row_height=16, size=6)

    def shortfall(self, case, key):
        strategy = self.strategy(case, key)
        if "first_shortfall_age" not in strategy:
            return None
        value = strategy["first_shortfall_age"]
        return value if value is not None else "None modeled"

    def pull_ahead(self, case, *, recommended=False):
        if recommended and self.recommended_name != self.selected_name:
            generated_case = self.recommended_cases.get(case["name"])
            if not generated_case and self.recommendation.get("verdict") == "Keep":
                return "Keep current"
            case = generated_case or {}
        if "break_even_age" not in case:
            return "Unavailable"
        age = case["break_even_age"]
        return age if age is not None else "Not within horizon"

    def cost_receipt(self, item, x, y, width=150):
        charges = item.get("charges") or {}
        self.rect(x, y, width, 187, RECEIPT)
        label = "As proposed" if item.get("selected") else (
            "Recommended" if item.get("name") == self.recommended_name else "Alternative")
        self.text(label, x + 9.75, y + 22.25, 15, SERIF)
        self.text(item.get("name"), x + 9, y + 31, 6.6, ink=MUTED, width=width - 18)
        for i, (label, key) in enumerate(COSTS):
            yy = y + 47 + i * 17
            self.line(x + 9, yy + 5, x + width - 8, dash=(1, 2))
            self.paragraph(label.replace("\n", " "), x + 9, yy - 6, width - 58, 6.2, lines=2)
            self.text(money(charges.get(key)), x + width - 9, yy + 2, 7, BOLD, align="right", width=42)
        self.text("Paid on day one", x + 9, y + 155, 7.5, BOLD)
        self.text(money(charges.get("total")), x + width - 9, y + 155, 8, BOLD, align="right", width=width - 79)
        if item.get("unpriced_costs"):
            self.text("Some costs need review", x + 9, y + 172, 6.8, BOLD, RED)
        else:
            self.text("Known charges from the analysis.", x + 9, y + 172, 6.6, ink=MUTED)
        for i in range(int(width / 7)):
            pos = x + i * 7 + 1
            self.line(pos, y + 187, pos + 3, y + 184, PAPER, 1.1)

    def costs(self):
        self.page("Costs", "What it really costs, and what history says")
        if self.alternatives:
            self.cost_receipt(self.selected or self.alternatives[0], M, 88)
        if self.second_receipt:
            self.cost_receipt(self.second_receipt, 199, 88)
        self.heading("Cost of staying put", 360, 97)
        base_ci = self.strategy(self.base, "CI")
        self.paragraph("Known day-one charges: " + money((base_ci.get("day1_charges") or {}).get("total")),
                       360, 105, 216, lines=3)
        self.line(360, 145, 576)
        self.heading("Hidden costs and trade-offs", 360, 158)
        warnings = self.recommendation.get("warnings") or self.selected.get("unpriced_costs") or []
        if warnings:
            self.paragraph(" · ".join(map(str, warnings)), 360, 164, 216, 7.6, ink=RED, lines=7)
        else:
            self.paragraph("The receipt shows modeled charges. Review the snapshot’s assumptions and cost inputs before acting.",
                           360, 164, 216, lines=6)
        horizon = max((age for age, _ in self.levels(self.base, "CI")), default=self.review_age)
        self.heading(f"Gross versus net, to age {horizon}", M, 309)
        line_keys = (("CI", "Today's portfolio", GREY), ("PI", "As proposed", AMBER), ("REC", "Recommended", BLUE))
        lines = [(label, color, (self.strategy(self.base, key).get("ages") or {}).get(str(horizon)) or {})
                 for key, label, color in line_keys]
        self.text("Outline: gross · Light: after fees and taxes paid · Solid: after tax on exit", M, 330, 6.2, ink=MUTED)
        self.text("Return per year · before and after costs", 315, 330, 6.3, ink=MUTED)
        cap = max([1, *(value for _, _, row in lines for key in ("gross_wealth", "wealth", "after_tax_wealth")
                         if number(value := row.get(key)))])
        for i, (label, color, row) in enumerate(lines):
            y = 351 + 24 * i
            gross, net, after = (row.get(key) for key in ("gross_wealth", "wealth", "after_tax_wealth"))
            self.text(label, M, y, 7.1, BOLD)
            if number(net):
                self.rect(133, y - 8, 103 * max(0, net) / cap, 9, TAN)
            if number(after):
                self.rect(133, y - 8, 103 * max(0, after) / cap, 9, color)
            if number(gross):
                width = 103 * max(0, gross) / cap
                self.c.setStrokeColor(color)
                self.c.setLineWidth(.6)
                self.c.setDash(2, 1)
                self.c.rect(133, H - y - 1, width, 9, fill=0, stroke=1)
                self.c.setDash()
            self.text(money(after, compact=True), 242, y, 7, BOLD)
            before, after_rate = (row.get(key) for key in
                                  ("annualised_return_before_costs", "annualised_return_after_costs"))
            rates = [p[field] for _, _, p in lines for field in
                     ("annualised_return_before_costs", "annualised_return_after_costs")
                     if number(p.get(field))]
            if number(before) and number(after_rate):
                lo, hi = min(rates), max(rates)
                a, b = [383 + 78 * (r - lo) / (hi - lo or 1) for r in (before, after_rate)]
                self.line(a, y - 3, b, ink=color, weight=1.3)
                self.dot(b, y - 3, 3.1, color)
                self.dot(a, y - 3, 3.1, PAPER, stroke=color, weight=1)
            self.text(f"{pct(before)} to {pct(after_rate)}", 472, y, 8.1, BOLD)
        self.line(M, 438, 576)
        self.paragraph("The pitch versus the bill. Compare the amount left after charges and taxes alongside the annual return.",
                       M, 445, BODY, 11, font=ITALIC, ink=RED, lines=2)
        self.line(M, 488, 576)
        self.heading("What the historical backtest says", M, 506)
        dates = self.series.get("dates") or []
        self.text(f"{dates[0]} to {dates[-1]}" if dates else "Common history unavailable", M, 520, 6.5, ink=MUTED)
        windows = self.series.get("windows") or {}
        rows = []
        for name, key in WINDOWS:
            metrics = (self.series if key == "max" else windows.get(key) or {}).get("window_metrics") or {}
            current, proposal = metrics.get("CI") or {}, metrics.get("PI") or {}
            row = (current.get("cagr"), proposal.get("cagr"), proposal.get("volatility"), proposal.get("max_drawdown"))
            if any(map(number, row)):
                rows.append((name, *(pct(v) if number(v) else "Unavailable" for v in row)))
        if rows:
            self.table(M, 533, [58, 62, 62, 63, 69], ["Window", "Today CAGR", "PI CAGR", "PI volatility", "PI drawdown"],
                       rows, row_height=14, size=6)
        else:
            issues = [str(row["message"]) for row in self.history.get("issues") or [] if row.get("message")]
            self.paragraph(" ".join(dict.fromkeys(issues)) or self.history.get("error") or "No comparable history was returned.",
                           M, 535, 314, 8, ink=MUTED, lines=5)
        self.heading("Whole household, replayed", 368, 520)
        summary = (self.replay.get("yearly") or {}).get("summary") or {}
        historical = [(label, color, (summary.get(key) or {}).get("after_tax"))
                      for key, label, color in line_keys[:2]]
        cap = max([1, *(value for _, _, value in historical if number(value))])
        if not any(number(value) for _, _, value in historical):
            self.paragraph(self.replay.get("error") or (self.replay.get("yearly") or {}).get("unavailable")
                           or "After-tax replay unavailable.", 368, 535, 208, 7, ink=MUTED, lines=5)
        for i, (label, color, value) in enumerate(historical):
            if not number(value):
                continue
            y = 550 + i * 23
            self.text(label, 368, y, 7, BOLD)
            self.rect(434, y - 8, 96 * max(0, value) / cap, 10, color)
            self.text(money(value, compact=True), 576, y, 7.5, BOLD, align="right")
        if number(summary.get("pi_ahead")) and number(summary.get("periods")):
            self.text(f"As proposed was ahead in {summary['pi_ahead']} of {summary['periods']} replay checkpoints.",
                      368, 606, 6.3, ink=MUTED, width=208)
        self.paragraph(self.history.get("error") or self.replay.get("error") or
                       "The historical replay uses observed market history where available. The forward view uses the modeled scenarios.",
                       M, 657, BODY, 10, font=SERIF, lines=3)
        if self.extra_receipts:
            self.heading("Day-one costs of the other proposals", M, 710)
            self.table(M, 714, [285, 125, 130], ["Proposal", "Capital gains tax", "Total"], [
                (item.get("name"), money((item.get("charges") or {}).get("tax_capital_gains_tax")),
                 money((item.get("charges") or {}).get("total"))) for item in self.extra_receipts[:3]
            ], row_height=9, size=6.4)
            if len(self.extra_receipts) > 3:
                self.text(f"{len(self.extra_receipts) - 3} more proposals in the dashboard.", 576, 751,
                          6, ink=MUTED, align="right")

    def decision(self):
        self.page("Decision", "The recommendation, and what would change it")
        self.line(M, 90, 576, ink=INK, weight=.9)
        self.heading("Recommendation", M, 105)
        self.text("The advisor reviews the assumptions and owns the final decision.", 576, 105,
                  6.5, ink=MUTED, align="right")
        choices = self.pick(self.alternatives, 3)
        if (self.recommended_cases and self.recommended_name
                and not any(item.get("name") == self.recommended_name for item in self.alternatives)):
            choices = [{
                "name": self.recommended_name, "verdict": "Recommended",
                "checkpoints": (self.recommended_cases.get("Base") or {}).get("checkpoints"),
                "outcomes": [{"scenario": name, "checkpoints": block.get("checkpoints")}
                             for name, block in self.recommended_cases.items()],
            }, *choices[:2]]
            self.sensitivity_age = comparison_age(choices, self.sensitivity_age, all_scenarios=True)
        verdict_styles = {"Switch": ("Consider", BLUE), "Keep": ("Decline", RED),
                          "Recommended": ("Consider", BLUE),
                          "Leans switch": ("Consider", BLUE), "Leans keep": ("Revisit later", AMBER)}
        for i, item in enumerate(choices):
            y = 112 + i * 38
            self.line(M, y, 576)
            label, color = verdict_styles.get(item.get("verdict"), (item.get("verdict") or "Needs review", AMBER))
            self.text(i + 1, M, y + 23.75, 25.5, ITALIC)
            self.text(label, 68, y + 25, 18, ITALIC, color, width=110)
            self.text(item.get("name"), 188, y + 25, 14, SERIF, width=288)
            self.text(money(self.checkpoint(item, self.review_age), compact=True, signed=True), 576, y + 23,
                      7.2, BOLD, color, "right", width=80)
        if not choices:
            self.paragraph("No proposed alternatives to compare.", M, 122, BODY)
        self.line(M, 233, 576, ink=INK)
        for i, (title, detail) in enumerate((
                ("Confirm the terms in writing", "Check the cost basis, the tax treatment and the terms of any contract."),
                ("Keep spending flexible", (self.recommendation.get("reasons") or
                 ["Review the outcome when returns are weak and spending needs change."])[0]),
                ("Review each year", "Run the comparison again when holdings, spending or costs change."))):
            x = M + i * 180
            if i:
                self.line(x - 8, 233, x - 8, 286)
            self.heading(title, x, 247)
            self.paragraph(detail, x, 253, 164, 6.8, lines=4)
        self.heading("Where each move gains or loses", M, 304)
        self.paragraph(f"After-tax gap versus today's portfolio at age {self.sensitivity_age}. Each dot is a modeled "
                       "scenario. Dashed lines group each proposal's results. The $0 line marks a tie.",
                       M, 312, 317, 6.5, ink=MUTED, lines=3)
        palette = (BLUE, RED, AMBER)
        names, scenarios = self.scenario_gap_points(choices)
        points = [(values, color, ()) for values, color in zip(scenarios, palette)]
        self.graph(M, 337, 320, 153, points, scenario_labels=names)
        for i, item in enumerate(choices):
            y = 298 + i * 59
            self.line(375, y, 576, ink=INK if not i else LINE)
            self.text(i + 1, 375, y + 18, 17, ITALIC, palette[i])
            self.paragraph(item.get("name"), 397, y + 6, 179, 7, font=BOLD, lines=2)
            state = item.get("base_verdict") or {}
            reasons = state.get("reasons") or []
            result = reasons[0] if reasons else "Dashboard verdict: " + (item.get("verdict") or "unavailable")
            self.paragraph(result, 397, y + 25, 179, 6.7, lines=3)
        checks = self.recommendation.get("checks") or []
        history_notes = self.history.get("notes") or []
        replay_notes = self.replay.get("notes") or []
        warnings = self.recommendation.get("warnings") or []
        columns = (
            ("How the numbers were made", [f"{c.get('name')}: {c.get('detail')}" for c in checks] or [
                "Day one includes the costs supplied by the dashboard.",
                "Scenario projections compare after-tax wealth at the same ages.",
                "The backtest applies the modeled transition to a shared historical window."]),
            ("Data and sources", (replay_notes or history_notes)[:4] or [
                "As supplied in the completed dashboard snapshot. See the Costs page for available historical metrics."]),
            ("Limits and disclosures", [*warnings, "Historical and simulated outcomes do not guarantee future performance.",
                                        "Amounts use the dashboard's cost and tax assumptions. Verify the inputs before acting."][:4]),
        )
        for i, (heading, lines) in enumerate(columns):
            x = M + i * 183
            self.line(x, 504, x + 174, ink=INK, weight=.7)
            self.heading(heading, x, 519)
            y = 527
            for n, item in enumerate(lines, 1):
                available_lines = min(4, int((697 - y) / (6.8 * 1.27)))
                if available_lines < 1:
                    break
                self.text(n, x, y + 8, 9, ITALIC, palette[i])
                y = self.paragraph(item, x + 12, y, 160, 6.8, lines=available_lines) + 7
                self.line(x, y - 4, x + 174)
        for x, width, title in ((M, 205, "Advisor review"), (258, 94, "Date"), (370, 206, "Client acknowledgement")):
            self.line(x, 730, x + width, ink=INK)
            self.text(title, x, 738, 6.2, ink=MUTED)

def build_proposal(payload: dict) -> bytes:
    """Render only the supplied results. This does not call the analysis engine."""
    if not isinstance(payload, dict) or not isinstance(payload.get("client"), dict):
        raise ValueError("A completed client analysis is required.")
    holdings = payload.get("current_holdings")
    if not isinstance(holdings, list) or not holdings or not all(isinstance(h, dict) for h in holdings):
        raise ValueError("The completed analysis must include current holdings.")
    if not isinstance(payload.get("historical"), dict) or not isinstance(payload.get("comparison"), dict):
        raise ValueError("Generate the proposal from the completed dashboard analysis.")
    output = BytesIO()
    report = Proposal(payload, output)
    for page in (report.cover, report.holdings, report.futures, report.costs, report.decision):
        page()
        report.c.showPage()
    report.c.save()
    return output.getvalue()
