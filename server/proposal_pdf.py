"""Typeset the client proposal using the completed dashboard analysis."""

from __future__ import annotations

from io import BytesIO
from math import asinh, ceil, floor, isfinite, log10
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph

W, H = letter
M, BODY = 36, 540
PAPER, INK, MUTED, BLUE, RED, LINE, PALE, AMBER, GREY, RECEIPT, LIGHT_LINE, TAN = map(colors.HexColor, (
    "#FAF8F3", "#10131A", "#5E636D", "#2A3CE0", "#E2472B", "#DDD8CC",
    "#E3E6FB", "#C98A14", "#6C717B", "#FFFFFF", "#EEEAE1", "#EFEADD",
))
FONT_DIR = Path(__file__).resolve().parents[1] / "input_page" / "fonts"
SERIF, ITALIC = "InstrumentSerif", "InstrumentSerifItalic"
BODY_FONT, BOLD = "ProposalSans", "ProposalSansBold"
AXIS, KPI_INK = map(colors.HexColor, ("#7A7F88", "#141B6E"))
SECTIONS = ("Verdict", "The client", "Costs", "Outlook", "Decision")
WINDOWS = (("1 year", "1yr"), ("3 years", "3yr"), ("5 years", "5yr"), ("10 years", "10yr"), ("Max", "max"))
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
pdfmetrics.registerFont(TTFont(BODY_FONT, FONT_DIR / "SchibstedGrotesk-Regular.ttf"))
pdfmetrics.registerFont(TTFont(BOLD, FONT_DIR / "SchibstedGrotesk-Bold.ttf"))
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


def safe(value, limit=165):
    return escape(clipped(value, limit))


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
    return sorted((int(age), item) for age, item in (rows or {}).items())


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
    def __init__(self, data, output):
        self.client = data["client"]
        self.current = data["current_holdings"]
        self.option = data.get("option") or {}
        self.name = safe(self.option.get("option_name") or "Current portfolio", 88)
        self.history = data["historical"]
        self.series = self.history.get("series") or {}
        self.compare = data["comparison"]
        self.replay = data.get("switch_replay") or {}
        self.plain = self.compare.get("plain") or {}
        self.scenarios = (self.plain.get("scenarios") or [])[:3]
        self.base = next((s for s in self.scenarios if s.get("name") == "Base"), next(iter(self.scenarios), {}))
        self.base_name = self.base.get("name") or "Base"
        self.strategies = self.base.get("strategies") or {}
        self.charges = self.strategies.get("PI", {}).get("day1_charges") or self.series.get("commodity_day1_charges") or {}
        self.mc = self.compare.get("scenarios") or {}
        self.other = self.compare.get("other") or {}
        self.other_cases = {case["name"]: case for case in self.other.get("scenarios") or [] if case.get("strategy")}
        self.verdict = (self.compare.get("overall") or {}).get("verdict")
        self.checkpoints = age_rows(self.base.get("comparison"))
        modeled_ages = (self.plain.get("client") or {}).get("eval_ages") or []
        self.horizon = max([90, *modeled_ages])
        self.client_name = self.client.get("persona_name") or self.client.get("persona_id") or "Client"
        self.alternatives = [item for item in data.get("alternatives") or [] if isinstance(item, dict)]
        if not self.alternatives and self.option:
            self.alternatives = [{"name": self.option.get("option_name"), "selected": True,
                                  "charges": self.charges, "checkpoints": self.base.get("comparison"),
                                  "verdict": self.verdict}]
        self.page_count = 5   # always five pages: extra proposals share one box on the Costs page (other_costs)
        self.page_number = 0
        self.c = Canvas(output, pagesize=letter, invariant=True)
        self.c.setTitle("Client investment transition proposal")
        self.c.setAuthor("Advisor Investment Transition")

    def text(self, content, x, top, size=9, font=BODY_FONT, color=INK, align="left"):
        self.c.setFillColor(color)
        self.c.setFont(font, size)
        draw = {"left": self.c.drawString, "center": self.c.drawCentredString, "right": self.c.drawRightString}[align]
        draw(x, H - top, content)

    def paragraph(self, content, x, top, width, size=8, font=BODY_FONT, color=INK, *, leading=None):
        style = ParagraphStyle("proposal", fontName=font, fontSize=size, leading=leading or size * 1.32, textColor=color)
        item = Paragraph(content, style)
        _, height = item.wrap(width, H)
        item.drawOn(self.c, x, H - top - height)
        return height

    def rect(self, x, top, width, height, fill, stroke=None, radius=0):
        c = self.c
        c.setFillColor(fill)
        if stroke:
            c.setLineWidth(.7)
            c.setStrokeColor(stroke)
        if radius:
            c.roundRect(x, H - top - height, width, height, radius, fill=1, stroke=int(stroke is not None))
        else:
            c.rect(x, H - top - height, width, height, fill=1, stroke=int(stroke is not None))

    def rule(self, x, top, x2, top2=None, color=LINE, weight=.55, dash=()):
        self.c.setStrokeColor(color)
        self.c.setLineWidth(weight)
        self.c.setDash(dash)
        self.c.line(x, H - top, x2, H - (top if top2 is None else top2))
        self.c.setDash()

    def dot(self, x, top, radius, fill, stroke=None):
        self.c.setFillColor(fill)
        self.c.setStrokeColor(stroke or fill)
        self.c.setLineWidth(.7)
        self.c.circle(x, H - top, radius, fill=1, stroke=int(stroke is not None))

    def ordinal(self, value, x, top, size=18, color=INK):
        self.text(str(value), x, top, size, ITALIC, color)

    def title(self, content, x, top, width=BODY, size=28.5, font=SERIF, color=INK, *, align="left"):
        length = pdfmetrics.stringWidth(content, font, size)
        self.text(content, x, top, min(size, size * width / max(1, length)), font, color, align)

    def heading(self, content, x, top):
        self.text(content, x, top, 9, BOLD)

    def callout(self, label, content, top, bottom, accent=RED):
        self.rule(M, top, M + BODY)
        self.rule(M, bottom, M + BODY)
        intro = f'<font name="{ITALIC}" color="{accent.hexval().replace("0x", "#")}">{label}</font>'
        self.paragraph(intro + " " + content, M, top + 6, BODY, 12, SERIF, leading=15.75)

    def page(self, section, title=None):
        self.page_number += 1
        self.rect(0, 0, W, H, PAPER)
        self.text("Transition review", M, 29.25, 10.5, ITALIC)
        self.text(SECTIONS[section - 1], W / 2, 29.25, 6.7, BOLD, align="center")
        suffix = f" of {self.page_count}"
        self.text(suffix, 576, 774.75, 6.4, color=MUTED, align="right")
        self.text(str(self.page_number), 576 - pdfmetrics.stringWidth(suffix, BODY_FONT, 6.4), 774.75, 12, ITALIC, align="right")
        ref = self.client.get("persona_id")
        label = clipped(self.client_name, 74)
        if ref and ref != self.client_name:
            label += ", ref " + clipped(ref, 24)
        self.title(label, 576, 29.25, 212, 6.7, BODY_FONT, MUTED, align="right")
        self.rule(M, 38.25, 576, color=INK, weight=.75)
        self.rule(M, 759.25, 576)
        self.text("Past results and simulations are evidence, not a guarantee. Amounts are in future (not inflation-adjusted) dollars unless marked.",
                  M, 774.75, 6.4, color=MUTED)
        if section != 1:
            self.title(title, M, 73.5)

    def finish(self):
        self.c.showPage()

    def table(self, columns, rows, x, top, *, size=7.3, gap=5, min_row=15, header_rule=LINE):
        widths = [width for _, width in columns]
        width = sum(widths)
        offset = x
        for label, cell_width in columns:
            self.paragraph(label, offset + 1, top, cell_width - gap, size, color=MUTED)
            offset += cell_width
        top += 13
        self.rule(x, top, x + width, color=header_rule, weight=.85)
        for row in rows:
            offset = x
            height = 0
            for content, cell_width in zip(row, widths):
                height = max(height, self.paragraph(content, offset + 1, top + 3, cell_width - gap, size))
                offset += cell_width
            top += max(height + 6, min_row)
            self.rule(x, top, x + width)
        return top

    def graph(self, paths, x, top, width, height, *, retire=None, shortfalls=()):
        points = [(age, value) for path, _ in paths for age, value in path]
        if not points:
            self.text("Series unavailable", x, top + 20, 7.4, color=MUTED)
            return
        start, end = min(a for a, _ in points), max(a for a, _ in points)
        step = tick_step(max(v for _, v in points), 4)
        high = max(step, ceil(max(v for _, v in points) / step) * step)
        scale_x = lambda age: x + (age - start) / (end - start or 1) * width
        scale_y = lambda value: top + (high - value) / high * height
        for val in (i * step for i in range(round(high / step) + 1)):
            y = scale_y(val)
            self.rule(x, y, x + width)
            self.text(money(val, compact=True, trim=True), x - 4, y + 2.3, 6.2, color=AXIS, align="right")
        if number(retire) and start < retire < end:
            rx = scale_x(retire)
            self.rule(rx, top, rx, top + height, INK, dash=(2, 2))
            self.text("retire", rx + 3, top + 7, 6.2, color=MUTED)
        for path, color in paths:
            for (a, v), (b, w) in zip(path, path[1:]):
                self.rule(scale_x(a), scale_y(v), scale_x(b), scale_y(w), color, 1.25 if color == AMBER else 2.05,
                          dash=(2, 1.4) if color == AMBER else ())
            if len(path) == 1:
                self.dot(scale_x(path[0][0]), scale_y(path[0][1]), 2.1, color)
        for age, color in shortfalls:
            if number(age) and start <= age <= end:
                xx, yy = scale_x(age), top + height - 3.5
                self.dot(xx, yy, 3, PAPER, color)
                self.rule(xx - 1.25, yy - 1.25, xx + 1.25, yy + 1.25, color)
                self.rule(xx - 1.25, yy + 1.25, xx + 1.25, yy - 1.25, color)
        tick = 10 if end - start >= 28 else 5
        age_ticks = {start, end} | {a for a in range(ceil(start / tick) * tick, int(end), tick) if a - start >= 4}
        for age in sorted(age_ticks):
            self.text(str(age), scale_x(age), top + height + 10, 6.3, color=AXIS, align="center")

    def legend(self, entries, x, top):
        for label, color in entries:
            self.rule(x, top - 2, x + 9, color=color, weight=2)
            self.text(label, x + 14, top, 7.8)
            x += 23 + pdfmetrics.stringWidth(label, BODY_FONT, 7.8)

    def summary(self):
        self.page(1)
        titles = {"Switch": ("Make the switch.", "It comes out ahead after every cost."),
                  "Keep": ("Do not switch.", "The current portfolio does better."),
                  "Leans switch": ("Probably switch.", "It is ahead more often than not."),
                  "Leans keep": ("Probably do not switch.", "It is behind more often than not."),
                  "Needs cost basis": ("Enter the cost basis first.", "The tax on selling depends on it.")}
        first, second = titles.get(self.verdict, ("Portfolio review.", "The figures are on the next pages."))
        self.title("Prepared for " + clipped(self.client_name, 92), M, 60.75, BODY, 7.9, BODY_FONT, MUTED)
        # The cover's background lines echo the reference using the actual historical replay.
        for x in (318, 377, 436, 495, 554):
            self.rule(x, 43.5, x, 232, colors.HexColor("#E1DED6"), .42)
        values = self.series.get("values") or {}
        paths = [(key, values[key]) for key in ("CI", "PI", "RI") if len(values.get(key) or []) > 1 and all(number(v) for v in values[key])]
        if paths:
            low = min(min(path) for _, path in paths)
            high = max(max(path) for _, path in paths)
            for key, path in paths:
                color = {"CI": "#C7C3BA", "PI": "#E9C989", "RI": "#8D98EE"}[key]
                if key == "CI" and len(paths) == 2:
                    color = "#8D98EE"
                samples = [path[round(i * (len(path) - 1) / 5)] for i in range(6)]
                for i, (a, b) in enumerate(zip(samples, samples[1:])):
                    self.rule(277 + i * 65.2, 122 - 54 * (a - low) / (high - low or 1),
                              277 + (i + 1) * 65.2, 122 - 54 * (b - low) / (high - low or 1), colors.HexColor(color), 1.1)
        self.title(first, M, 114, size=54)
        self.title(second, M, 164.25, size=54, font=ITALIC, color=BLUE)
        total = sum(h["current_market_value"] for h in self.current if number(h.get("current_market_value")))
        detail = (f"We compared {len(self.alternatives)} proposal{'s' if len(self.alternatives) != 1 else ''} with "
                  f"the current {money(total)} portfolio, after fees, taxes and yearly spending. "
                  f"This report covers <b>{self.name}</b>." if self.alternatives
                  else f"The review covers your {money(total)} current portfolio.")
        self.paragraph(detail, M, 183, 475, 10.5, leading=15.75)
        rows = list(enumerate(self.alternatives, 1))
        selected = next((row for row in rows if row[1].get("selected")), None)
        shown = rows[:5] if selected is None or selected in rows[:5] else [*rows[:4], selected]
        final_age = self.checkpoints[-1][0] if self.checkpoints else None
        age = comparison_age(self.alternatives, final_age)
        if age is None:
            ages = [a for _, item in shown for a, _ in age_rows(item.get("checkpoints"))]
            age = max(ages) if ages else None
        heading = f"How much more or less the client has at age {age}" if age else "How much more or less the client has"
        self.text(heading, M, 251.25, 9.7, BOLD)
        self.text("After tax, at steady " + clipped(self.base_name, 20) + "-case growth, against making no change",
                  M + pdfmetrics.stringWidth(heading, BOLD, 9.7) + 8, 251.25, 7, color=MUTED)
        if not self.scenarios:
            self.paragraph(safe(self.compare.get("error") or "Scenario results are unavailable in this snapshot."), M, 258, BODY)
        self.verdict_chart(shown, age)
        if age is not None and final_age is not None and age < final_age:
            self.text(f"Age {age} is the last age at which any proposal differs from the current portfolio in the {clipped(self.base_name, 20)} case.",
                      M, 448, 6.6, color=MUTED)
        elif len(rows) > len(shown):
            self.text("The Costs page lists the day-one cost of every proposal.", M, 446, 7, color=MUTED)
        stat = self.mc.get(self.base_name) or {}
        break_even = self.base.get("break_even_age")
        self.kpis([
            ("Cost to switch, paid once", money(self.charges.get("total")), "Tax and charges on day one"),
            (f"Chance the money lasts to {self.horizon}", pct(stat.get("prob_lasts")), f"Without switching: {pct(stat.get('current'))}"),
            ("Yearly spending in retirement", money(self.client.get("annual_income_need")), "Today's dollars, as entered"),
            ("Switch pays for itself", "No cost to recover" if self.charges.get("total") == 0 else
             f"by age {break_even}" if break_even is not None else "—",
             "Age from which it stays ahead, after tax" if break_even is not None
             else f"It does not get ahead by age {self.horizon}" if self.base else "Unavailable"),
        ], 461.25)
        width = BODY / 3
        proposals = rows[:3] if selected is None or selected in rows[:3] else [*rows[:2], selected]
        actions = []
        for index, item in proposals:
            verdict = item.get("verdict")
            label, color = self.verdict_style(verdict)
            charges = item.get("charges") or {}
            stats = item.get("base_verdict") or {}
            reason = (f"Ahead of the current portfolio in {stats['prob_ahead']:.0%} of simulated markets. "
                      if number(stats.get("prob_ahead")) else "")
            actions.append((label, safe(item.get("name"), 75),
                            reason + "Costs " + money(charges.get("total")) + " on day one.", color, index))
        if len(actions) < 3:
            actions.extend(self.cover_facts()[:3 - len(actions)])
        for i, (label, title, note, color, badge) in enumerate(actions):
            self.action_card(M + i * width, 546, width, label, title, note, color, badge, divider=i > 0)
        self.rule(M, 650.25, W - M, color=INK, weight=.75)
        self.text("Inside", M, 671.25, 14.25, SERIF)
        captions = ("Who the client is, and the trades", "Day-one costs and the past record",
                    "Poor, average and strong markets", "Recommendation and next steps")
        numbers = {2: 2, 3: 3, 4: self.page_count - 1, 5: self.page_count}
        for i, (name, detail) in enumerate(zip(SECTIONS[1:], captions), 2):
            x = M + 42 + (i - 2) * 127
            self.text(str(numbers[i]), x, 672, 15, SERIF, BLUE)
            self.text(name, x + 17, 667.5, 7.8, BOLD)
            self.paragraph(detail, x + 17, 670, 104, 6.7, color=MUTED)

    def cover_facts(self):
        """Three plain facts for the cover when there are fewer than three proposals: poor markets, cost, the past."""
        bear = self.scenarios[0] if self.scenarios else {}
        short = [bear.get("strategies", {}).get(key, {}).get("first_shortfall_age") for key in ("CI", "PI")]
        when = lambda age: f"at age {age}" if age is not None else f"not before {self.horizon}"
        risk = (f"The money runs short {when(short[1])} with the proposal and {when(short[0])} without it."
                if bear and any(age is not None for age in short) else
                f"Neither portfolio runs short before age {self.horizon}." if bear else "The poor-market case was not available.")
        parts = sorted(((self.charges.get(key), label.replace(chr(10), " ")) for label, key in COSTS
                        if number(self.charges.get(key)) and self.charges[key] > 0), reverse=True)
        cost = (f"{money(self.charges.get('total'))} in total. The largest part: {parts[0][1].lower()}, {money(parts[0][0])}."
                if parts else "Nothing is paid on day one." if self.charges.get("total") == 0 else "See the Costs page.")
        stats = self.series.get("window_metrics") or {}
        ci, pi = stats.get("CI", {}).get("cagr"), stats.get("PI", {}).get("cagr")
        dates = self.series.get("dates") or []
        past = (f"From {str(dates[0])[:4]} to {str(dates[-1])[:4]} the proposal returned {pct(pi)} a year and the current portfolio {pct(ci)}."
                if number(ci) and number(pi) and dates else "No shared price history was available.")
        return [("Risk", "If markets are poor (Bear case)", risk, AMBER, None),
                ("Cost", "What is paid on day one", cost, BLUE, None),
                ("Past", "What actually happened", past, GREY, None)]

    def verdict_chart(self, rows, age):
        marks = []
        for index, item in rows:
            scores = dict(age_rows(item.get("checkpoints")))
            value = scores.get(age, {}).get("difference_after_tax")
            marks.append((index, item, value))
        values = [v for _, _, v in marks if number(v)]
        low, high = min([0, *values]), max([0, *values])
        step = tick_step(high - low, 4)
        bottom, ceiling = floor(low / step), ceil(high / step)
        left, right = 250, 525
        x_at = lambda val: left + (val / step - bottom) / max(1, ceiling - bottom) * (right - left)
        zero = x_at(0)
        baseline = 430
        if values:
            for i in range(bottom, ceiling + 1):
                val = i * step
                x = x_at(val)
                self.rule(x, 257, x, baseline, dash=(1.2, 2.2))
                self.text(money(val, signed=True, compact=True, trim=True), x, 442, 6.5, color=AXIS, align="center")
            self.rule(zero, 257, zero, baseline, color=LINE, weight=.9)
        standard = [row for row in marks if not row[1].get("selected")]
        select = next((row for row in marks if row[1].get("selected")), None)
        items = [(271 + i * 28, row) for i, row in enumerate(standard)]
        if select:
            top = 403 if len(standard) >= 3 else 369 if standard else 271
            items.append((top, select))
            if standard:
                self.rule(M, top - 16, M + BODY)
        for top, (index, item, value) in items:
            self.verdict_label(index, item, top)
            if number(value):
                color = BLUE if value >= 0 else RED
                endpoint = x_at(value)
                height = 19 if item.get("selected") and standard else 13
                if value:
                    self.rect(min(endpoint, zero), top + 1, abs(endpoint - zero), height, color, radius=1.6)
                    label = money(value, signed=True, compact=True)
                    x = endpoint + (5 if value > 0 else -5)
                    align = "left" if value > 0 else "right"
                    if value < 0 and x - pdfmetrics.stringWidth(label, BOLD, 8.4) < 230:
                        x, align = zero + 5, "left"
                    self.text(label, x, top + height * .75, 8.4, BOLD, color, align)
                else:
                    self.text("No difference", zero + (5 if zero < 480 else -5), top + 10, 7, color=MUTED,
                              align="left" if zero < 480 else "right")
            else:
                self.text("Unavailable", left + 5, top + 11, 7, color=MUTED)

    def verdict_label(self, index, item, top):
        _, color = self.verdict_style(item.get("verdict"))
        self.ordinal(index, M + 5, top + 10, 15, color)
        name = safe(item.get("name"), 76)
        height = self.paragraph(name, M + 22, top - 5, 207, 8.1, BOLD)
        cost = money((item.get("charges") or {}).get("total"))
        self.text(f"Day-one cost {cost}" + (" · covered in this report" if item.get("selected") else ""),
                  M + 22, top + height + 1, 6.7, color=MUTED)

    @staticmethod
    def verdict_style(verdict):
        return {"Switch": ("Switch", BLUE), "Keep": ("Don’t switch", RED),
                "Leans switch": ("Probably switch", AMBER), "Leans keep": ("Probably not", AMBER),
                "Needs cost basis": ("Needs cost basis", AMBER)}.get(verdict, ("Review", GREY))

    def kpis(self, items, top):
        width = BODY / 4
        self.rule(M, top, M + BODY, color=INK, weight=.75)
        self.rule(M, top + 73.5, M + BODY)
        for i, (label, value, note) in enumerate(items):
            edge = M + i * width
            if i:
                self.rule(edge, top, edge, top + 73.5)
            x = edge + (11 if i else 0)
            self.text(label, x, top + 14.25, 7, color=MUTED)
            self.title(value, x, top + 39, width - 20, 23.25)
            self.paragraph(note, x, top + 44, width - 20, 6.6, color=MUTED)

    def action_card(self, x, top, width, label, title, note, color, badge=None, *, divider=False):
        if divider:
            self.rule(x, top, x, top + 88)
            x += 12
            width -= 12
        self.rule(x, top + 28, x + width - 12, color=color, weight=1.5)
        if badge is not None:
            self.ordinal(badge, x, top + 18, 22)
        self.text(label, x + (16 if badge is not None else 0), top + 18, 15.75, ITALIC, color)
        used = self.paragraph(title, x, top + 34, width - 13, 8.4, BOLD, leading=10.5)
        self.paragraph(note, x, top + 35 + used, width - 13, 7.2, leading=10.5)

    def brief(self):
        self.page(2, "The client today, and the proposed trades")
        client = self.client
        modeled = self.plain.get("client") or {}
        current_age, retirement_age = client.get("current_age"), client.get("retirement_age")
        timing = f"Age {current_age} today" if number(current_age) else "Current age unavailable"
        if number(current_age) and number(retirement_age):
            timing = f"In {max(0, retirement_age - current_age)} years · " + timing
        facts = [
            ("Retire at", clipped(retirement_age), timing),
            ("Spending in retirement", money(client.get("annual_income_need")) + " a year", "Today's dollars, as entered"),
            ("Salary until then", money(client.get("current_earned_income")) + " a year", "Before tax"),
            ("Other retirement income", money(client.get("other_retire_income")) + " a year", "Pension and similar, as entered"),
            ("State and filing", clipped(client.get("state_code"), 16) + " · " + clipped(client.get("filing_status"), 18), "Used to work out tax"),
            ("Inflation", pct(modeled.get("inflation", client.get("inflation_assumption"))) + " a year", "Assumed for every year"),
        ]
        width = (BODY - 24) / 3
        for i, (label, value, note) in enumerate(facts):
            x, top = M + i % 3 * (width + 12), 88.5 + i // 3 * 47.25
            self.rule(x, top, x + width, weight=1, color=INK)
            self.text(label, x, top + 11, 7.4, color=MUTED)
            self.title(value, x, top + 26, width, 11.5, BOLD)
            self.text(note, x, top + 37, 6.9, color=MUTED)
        buckets = {}
        by_id = {h.get("holding_id"): h for h in self.current}
        # a row that keeps the same holding at the same value is not a trade
        same = lambda row: (lambda old: bool(old) and holding(old) == holding(row)
                            and old.get("current_market_value") == row.get("proposed_value"))(by_id.get(row.get("replaces")))
        selected = [row for row in self.option.get("holdings") or [] if not same(row)]
        touched = {row["replaces"]: i for i, row in enumerate(selected, 1) if row.get("replaces")}
        for row in self.current:
            raw = row.get("account_tax_wrapper")
            label = {"TAXABLE": "Taxable accounts", "IRA": "Traditional IRA", "ROTH_IRA": "Roth IRA",
                     "TRAD_IRA": "Traditional IRA", "TAX_DEFERRED": "Tax-deferred"}.get(raw, clipped(raw or "Taxable accounts", 24))
            buckets.setdefault(label, []).append(row)
        total = sum(row["current_market_value"] for row in self.current if number(row.get("current_market_value")))
        self.heading("The " + money(total) + " portfolio, by account type", M, 202.5)
        self.text("Outlined boxes are the holdings the proposal changes. The numbers match the trades below.", M, 215.25, 7, color=MUTED)
        self.allocation(buckets, touched, M, 225.5, 330, 217)
        x = 382.5
        self.heading("What is proposed", x, 202.5)
        self.paragraph(f"<b>{self.name}</b>: {len(selected)} trade{'s' if len(selected) != 1 else ''}, listed below. "
                       f"Tax and charges on day one: {money(self.charges.get('total'))}.",
                       x, 207, 193, 7.9, leading=12)
        self.rule(x, 291, x + 193, color=BLUE, weight=1.5)
        self.text("How the two are compared", x, 306.75, 9, BOLD, KPI_INK)
        self.paragraph("Both portfolios go through the same simulated markets. We compare what is left after tax, "
                       f"and whether the yearly spending is covered to age {self.horizon}.", x, 313, 193, 7.9, leading=12)
        self.heading("The proposed trades", M, 462)
        if selected:
            shown = selected[:4]
            for label, x in (("Buy (and what it replaces)", 63), ("Amount, before to after", 214.5), ("Value after", 336), ("Fees and terms", 403.5)):
                self.text(label, x, 477, 6.7, color=MUTED)
            row_height = 57 if len(shown) <= 3 else 41
            for i, row in enumerate(shown, 1):
                y = 484 + (i - 1) * row_height
                self.rule(M, y, M + BODY, color=INK if i == 1 else LINE)
                self.ordinal(i, M, y + 21, 18, (RED, BLUE, AMBER)[(i - 1) % 3])
                old = by_id.get(row.get("replaces"))
                old_label = safe(holding(old), 44) if old else "New holding"
                new_label = "Sell in full" if row.get("proposed_value") == 0 else safe(holding(row), 44)
                title = new_label if old else "Add " + new_label
                used = self.paragraph(title, 63, y + 6, 142, 8.4, BOLD)
                self.paragraph(old_label, 63, y + 7 + used, 142, 6.9, color=MUTED)
                amount = row.get("proposed_value")
                prior_amount = (old or {}).get("current_market_value")
                self.paragraph(f"{money(prior_amount)} to {money(amount)}" if old else "New holding",
                               214.5, y + 6, 113, 7.3)
                self.title(money(amount), 336, y + 19, 64, 14.2)
                self.paragraph(safe(terms(row) or "—", 83), 403.5, y + 6, 170, 7.3)
            self.rule(M, 484 + len(shown) * row_height, M + BODY)
            if len(selected) > len(shown):
                self.text(f"{len(selected) - len(shown)} more trades are listed on the results page.", M, 658, 6.5, color=MUTED)
        else:
            self.paragraph("No trades were entered for this proposal.", M, 487, BODY)
        untouched = sum(1 for row in self.current if row.get("holding_id") not in touched)
        self.rule(M, 662, M + BODY)
        self.paragraph(f"<b>Left unchanged:</b> {untouched} of {len(self.current)} current holdings.",
                       M, 668, BODY, 7.3)

    def allocation(self, buckets, touched, x, top, width, height):
        groups = list(buckets.items())
        if len(groups) > 3:
            groups = [*groups[:2], ("Other accounts", [r for _, rows in groups[2:] for r in rows])]
        groups = [(name, sorted(rows, key=lambda row: -(row.get("current_market_value") or 0)))
                  for name, rows in groups]
        totals = [sum(max(0, row.get("current_market_value") or 0) for row in rows) for _, rows in groups]
        free = width - 3 * (len(groups) - 1)
        for (name, rows), total, fill in zip(groups, totals, (TAN, PALE, colors.HexColor("#DADCE0"))):
            col = 65 + (free - 65 * len(groups)) * (total / sum(totals) if sum(totals) else 1 / len(groups))
            self.title(f"{name} {money(total, compact=True)}", x, top + 6, col - 1, 8, BOLD)
            y = top + 13
            tiles = [(holding(row), row.get("current_market_value") or 0, terms(row), touched.get(row.get("holding_id")))
                     for row in rows[:4]]
            if len(rows) > 4:
                tiles.append((f"{len(rows) - 4} more holdings", sum(row.get("current_market_value") or 0 for row in rows[4:]), "",
                              None))
            free_height = height - 13 - 3 * (len(tiles) - 1) - 27 * len(tiles)
            for label, amount, note, mark in tiles:
                tile = 27 + free_height * (max(0, amount) / total if total else 1 / len(tiles))
                self.rect(x, y, col, tile, fill, INK if mark else None, 2)
                if mark:
                    self.ordinal(mark, x + col - 16, y + 18, 18)
                self.title(clipped(label, 39), x + 6.5, y + 12, col - (23 if mark else 13), 8.2, BOLD)
                self.title(money(amount), x + 6.5, y + 24.5, col - 13, 9.7, BOLD)
                if note and tile > 48:
                    self.paragraph(safe(note, 55), x + 5, y + 26, col - 10, 6.8, color=MUTED)
                y += tile + 3
            x += col + 3

    def futures(self):
        self.page(4, "The outlook: poor, average and strong markets")
        self.paragraph("Bear, Base and Bull assume slow, average and fast stock growth. Charts: portfolio value by age, after fees, "
                       "taxes and yearly spending. Tables: what is left after tax. A ringed cross marks the first year spending "
                       "cannot be paid.", M, 87, 520, 7.9, leading=12)
        legend = [("Today's portfolio", GREY), ("As proposed", AMBER)]
        if self.other_cases:
            legend.append(("Other proposal", BLUE))
            self.paragraph("Other proposal: " + safe(self.other.get("name"), 88), 378, 116, 193, 6.6, color=MUTED)
        self.legend(legend, M, 126)
        if not self.scenarios:
            self.paragraph(safe(self.compare.get("error") or "Scenario results are unavailable in this snapshot."), M, 140, BODY)
            return
        width = (BODY - 30) / 3
        for i, scenario in enumerate(self.scenarios):
            self.scenario_card(scenario, M + i * (width + 15), width)
        bear = self.scenarios[0]
        ages = [bear.get("strategies", {}).get(key, {}).get("first_shortfall_age") for key in ("CI", "PI")]
        if any(age is not None for age in ages):
            labels = [f"at age {age}" if age is not None else f"not before age {self.horizon}" for age in ages]
            message = f"Current portfolio: {labels[0]}. Proposal: {labels[1]}."
            shortfall_title = f"In the {safe(bear.get('name'), 20)} case the money runs short."
        else:
            message = f"Neither portfolio runs short of money before age {self.horizon}."
            shortfall_title = f"{safe(bear.get('name'), 20)} case."
        self.callout(shortfall_title, message, 362, 407.5)
        self.heading(f"In 100 simulated markets, how often does the money last to {self.horizon}?", M, 426)
        stat = self.mc.get(self.base_name) or {}
        settings = stat.get("settings") or {}
        how = "Each one is a run of real past market years, so crashes and recoveries are included."
        self.paragraph(f"{safe(self.base_name, 20)} case · {safe(stat.get('draws'))} simulated markets. "
                       f"{how} Both portfolios face the same ones.",
                       M, 432, 355, 7, color=MUTED)
        probabilities = [("Today's portfolio", stat.get("current"), GREY),
                         ("As proposed", stat.get("prob_lasts"), AMBER)]
        if self.other_cases:
            probabilities.append(("Other proposal", self.other_cases.get(self.base_name, {}).get("prob_lasts"), BLUE))
        for i, (label, rate, color) in enumerate(probabilities):
            self.probability(label, rate, color, M + i * 129, 462)
        x = 420
        self.heading("By market case", x, 426)
        self.text(f"Chance the money lasts to {self.horizon}.", x, 439, 7, color=MUTED)
        columns = [("Case", 44), ("Current", 39), ("Proposed", 39)]
        if self.other_cases:
            columns.append(("Other", 36))
        self.table(columns, [
            (safe(b["name"], 20), pct(self.mc.get(b["name"], {}).get("current")),
             pct(self.mc.get(b["name"], {}).get("prob_lasts")),
             pct(self.other_cases.get(b["name"], {}).get("prob_lasts"))) for b in self.scenarios
        ], x, 447.5, min_row=15)
        self.break_even_timeline()
        x = 334.5
        self.heading("How big is the difference?", x, 597.75)
        stat = self.mc.get(self.base_name) or {}
        if stat:
            self.paragraph(f"{safe(self.base_name, 20)} case, {safe(stat.get('draws'))} simulated markets: how often the money "
                           f"lasts, and the middle after-tax difference at age {self.horizon}.",
                           x, 604.5, 241.5, 7, color=MUTED)
            rows = [("Today's portfolio", pct(stat.get("current")), "—"),
                    ("As proposed", pct(stat.get("prob_lasts")), money(stat.get("typical_gain"), signed=True))]
            other = self.other_cases.get(self.base_name) or {}
            if other:
                rows.append(("Other proposal", pct(other.get("prob_lasts")), "—"))
            self.table([("Portfolio", 114), ("Money lasts", 65), ("Middle difference", 63)],
                       rows, x, 630, size=6.7, min_row=15.75)
        else:
            self.paragraph("Simulation results were unavailable.", x, 608.5, 242, 7.4, color=MUTED)

    def break_even_timeline(self):
        self.heading("From what age is the proposal ahead?", M, 597.75)
        self.text("The first age from which it stays ahead of the current portfolio, after tax.", M, 610.5, 7, color=MUTED)
        ages = sorted({age for b in self.scenarios for age, _ in age_rows(b.get("comparison"))})
        if not ages:
            return
        first, last = ages[0], ages[-1]
        x_at = lambda age: 180 + (age - first) / max(last - first, 1) * 122
        for age in (ages if len(ages) <= 4 else [*ages[:3], last]):
            x = x_at(age)
            self.text(str(age), x, 625.5, 6.5, color=AXIS, align="center")
            self.rule(x, 629.5, x, 730.5, dash=(1, 2))
        for i, case in enumerate(self.scenarios):
            y = 637.5 + i * 33
            name = case.get("name")
            self.title(clipped(name, 16), M, y + 1, 27, 7.7, BOLD)
            rows = [("As proposed", case.get("break_even_age"), AMBER)]
            if self.other_cases:
                rows.insert(0, ("Other proposal", self.other_cases.get(name, {}).get("break_even_age"), BLUE))
            for j, (label, age, color) in enumerate(rows):
                yy = y + j * 14.5
                self.dot(63, yy - 1.5, 2.4, color)
                self.text(label, 68.25, yy + 1, 6.7, color=MUTED)
                self.rule(139.5, yy, 302, weight=1.5)
                if number(age) and first <= age <= last:
                    self.rule(x_at(age), yy, 302, color=color, weight=1.7)
                    self.dot(x_at(age), yy, 3.6, color, PAPER)
                else:
                    self.text(f"not by {last}", 302, yy - 3, 6.5, color=AXIS, align="right")

    def scenario_card(self, block, x, width):
        self.rule(x, 133.5, x + width, color=INK, weight=.75)
        self.title(clipped(block.get("name"), 30), x, 151.5, width, 15.75)
        self.text(f"stocks {pct(block.get('rates', {}).get('EQUITY'))} a year plus dividends, inflation {pct(block.get('inflation'))}",
                  x, 161.25, 6.6, color=MUTED)
        paths = []
        marks = []
        strategies = block.get("strategies") or {}
        portfolios = [(strategies.get("CI", {}), "Current", GREY), (strategies.get("PI", {}), "Proposed", AMBER)]
        if self.other_cases:
            portfolios.append((self.other_cases.get(block.get("name"), {}).get("strategy", {}), "Other", BLUE))
        for strategy, label, color in portfolios:
            yearly = strategy.get("yearly") or []
            path = [(row["age"] + 1, row["wealth_end"]) for row in yearly if number(row.get("age")) and number(row.get("wealth_end"))]
            if yearly and number(yearly[0].get("age")) and number(yearly[0].get("wealth_start")):
                path.insert(0, (yearly[0]["age"], yearly[0]["wealth_start"]))
            paths.append((path, color))
            marks.append((label, dict(age_rows(strategy.get("ages"))), color))
        self.graph(paths, x + 29, 173, width - 35, 103, retire=self.client.get("retirement_age"),
                   shortfalls=[(s.get("first_shortfall_age"), color) for s, _, color in portfolios])
        ages = sorted({age for _, values, _ in marks for age in values})
        if len(ages) > 4:
            ages = [*ages[:3], ages[-1]]
        if not ages:
            return
        space = (width - 49) / len(ages)
        self.text("After tax, at", x, 303, 6.5, color=MUTED)
        for i, age in enumerate(ages):
            self.text(str(age), x + 45 + (i + 1) * space, 303, 6.6, color=MUTED, align="right")
        for j, (label, values, color) in enumerate(marks):
            top = 317 + j * 14.5
            self.rule(x, top - 8, x + width)
            self.rect(x, top - 4.7, 4.4, 4.4, color, radius=.5)
            self.text(label, x + 7, top, 7.5, ITALIC)
            for i, age in enumerate(ages):
                record = values.get(age) or {}
                out = record.get("money_lasts") is False
                self.text("spent" if out else money(record.get("after_tax_wealth"), compact=True), x + 45 + (i + 1) * space,
                          top, 6.6, BOLD, RED if out else INK, align="right")

    def probability(self, label, rate, color, x, top):
        self.rect(x, top - 3.25, 6.5, 6.5, color, radius=.75)
        self.text(label, x + 11, top + 2.5, 7.8, BOLD)
        if number(rate):
            for i in range(100):
                fill = i < round(100 * rate)
                self.dot(x + 4 + i % 10 * 8.4, top + 13 + i // 10 * 8.4, 2.65, color if fill else PAPER,
                         None if fill else LINE)
        shown = pct(rate)
        self.text(shown, x, top + 109.75, 12, SERIF)
        self.text(f"last to age {self.horizon}" if number(rate) else "Result unavailable",
                  x + pdfmetrics.stringWidth(shown, SERIF, 12) + 2, top + 109.75, 7, color=MUTED)

    def receipt_paper(self, x, top, width, height):
        c = self.c
        path = c.beginPath()
        path.moveTo(x, H - top)
        path.lineTo(x + width, H - top)
        path.lineTo(x + width, H - top - height + 5)
        teeth = round(width / 9)
        for i in range(teeth):
            path.lineTo(x + width - (i + .5) * width / teeth, H - top - height)
            path.lineTo(x + width - (i + 1) * width / teeth, H - top - height + 5)
        path.close()
        c.setFillColor(RECEIPT)
        c.drawPath(path, fill=1, stroke=0)

    def other_costs(self, items, x, top, width):
        """One receipt for every proposal this report does not cover: its day-one total and what that is made of.
        It takes the second receipt's place when more than two proposals were compared, so the report stays at five
        pages; the results page has each proposal's full breakdown."""
        inner, room = width - 19, 125   # as tall as the tallest single receipt beside it, and no taller
        style = ParagraphStyle("other-cost", fontName=BODY_FONT, fontSize=6.2, leading=7.4, textColor=MUTED)
        rows, used = [], 0
        for index, item in items:
            charges = item.get("charges") or {}
            tax = sum(charges[key] for _, key in COSTS[:4] if number(charges.get(key)))
            parts = [f"{label} {money(value)}" for label, value in (
                ("tax", tax), ("exit charges", charges.get("exit_and_surrender")),
                ("purchase fees", charges.get("purchase_fees"))) if number(value) and value]
            if not number(charges.get("total")):
                detail = "The cost breakdown was not available."
            else:
                detail = " · ".join(parts) + "." if parts else "Nothing is paid on day one."
                detail = detail[:1].upper() + detail[1:]
            if item.get("unpriced_costs"):
                detail += " Some costs still need review."
            note = Paragraph(escape(detail), style)
            row = 9 + note.wrap(inner - 13.5, H)[1] + 6
            more = len(items) - len(rows) - 1   # proposals still to list after this one
            if used + row + (10 if more else 0) > room and rows:
                break
            rows.append((index, item, note, row))
            used += row
        left = len(items) - len(rows)
        body = max(30, used + (10 if left else 0))
        height = 80 + body
        self.receipt_paper(x, top, width, height)
        self.title("Other proposals", x + 9.5, top + 20, inner, 15.75)
        self.paragraph("Day-one cost of each, on its own", x + 9.5, top + 24, inner, 6.3, color=MUTED, leading=7.3)
        y = top + 47
        for index, item, note, row in rows:
            total = money((item.get("charges") or {}).get("total"))
            total_width = pdfmetrics.stringWidth(total, BOLD, 6.9)
            name, name_width = clipped(item.get("name"), 66), inner - 13.5 - total_width - 6
            while len(name) > 1 and pdfmetrics.stringWidth(name, BOLD, 6.9) > name_width:
                name = name[:-2].rstrip() + "…"
            self.ordinal(index, x + 9.5, y, 10.5, MUTED)
            self.text(name, x + 23, y, 6.9, BOLD)
            self.text(total, x + width - 9.5, y, 6.9, BOLD, align="right")
            note.drawOn(self.c, x + 23, H - (y + 3) - note.height)
            y += row
        if left:
            self.text(f"{left} more {'proposal is' if left == 1 else 'proposals are'} on the results page.",
                      x + 9.5, y, 6.2, color=MUTED)
        y = top + 43 + body
        self.rule(x + 10, y, x + width - 10, color=INK, dash=(2, 1.5))
        self.paragraph("Each is taken out of the portfolio on the day of that switch. The results page has every "
                       "proposal's full breakdown.", x + 9.5, y + 6, inner, 6.4, color=MUTED, leading=8.35)
        return height

    def receipt(self, item, index, x, top, width):
        charges = item.get("charges") or {}
        costly = any(number(charges.get(key)) and charges[key] for _, key in COSTS)
        # list only the lines that cost something; a free switch still shows its zero lines
        listed = lambda key: number(charges.get(key)) and (bool(charges[key]) or not costly)
        present = [(label, charges[key]) for label, key in COSTS if listed(key)]
        row_heights = {"tax_capital_gains_tax": 21.5, "tax_roth_conversion_tax": 21.5,
                       "tax_distribution_tax": 21.5, "tax_early_withdrawal_penalty": 13.5,
                       "exit_and_surrender": 13.5, "purchase_fees": 13.5}
        body = max(30, sum(row_heights[key] for _, key in COSTS if listed(key)))
        height = 92 + body
        self.receipt_paper(x, top, width, height)
        self.title("As proposed" if item.get("selected") else f"Proposal {index}", x + 9.5, top + 20, width - 19, 15.75)
        self.paragraph(safe(item.get("name"), 66), x + 9.5, top + 24, width - 19, 6.3, color=MUTED, leading=7.3)
        if not present:
            self.paragraph("The cost breakdown was not available.", x + 10, top + 51, width - 20, 7.1)
        y = top + 45
        for label, key in COSTS:
            value = charges.get(key)
            if not listed(key):
                continue
            val = money(value)
            val_width = pdfmetrics.stringWidth(val, BOLD, 6.9)
            label_width = min(89, width - val_width - 34)
            self.paragraph(label.replace("\n", "<br/>"), x + 9.5, y - 7, label_width, 6.8, leading=8)
            self.rule(x + label_width + 12, y - 2, x + width - val_width - 12, color=MUTED, dash=(.5, 1.4))
            self.text(val, x + width - 9.5, y, 6.9, BOLD, align="right")
            y += row_heights[key]
        y = top + 43 + body
        self.rule(x + 10, y, x + width - 10, color=INK, dash=(2, 1.5))
        self.text("Known day-one costs" if item.get("unpriced_costs") else "Paid on day one", x + 9.5, y + 11, 8, BOLD)
        self.text(money(charges.get("total")), x + width - 9.5, y + 11, 8.25, BOLD, align="right")
        self.paragraph("Some costs still need review." if item.get("unpriced_costs")
                       else "Taken out of the portfolio on the day of the switch.", x + 9.5, y + 21, width - 19,
                       6.4, color=MUTED, leading=8.35)
        return height

    def costs_and_history(self):
        self.page(3, "What the switch costs, and how both did in the past")
        receipts = list(enumerate(self.alternatives, 1))
        ordered = sorted(receipts, key=lambda pair: not pair[1].get("selected"))
        # the proposal this report covers has its own receipt; one other proposal has a second receipt beside it, and
        # two or more share one box there, so the report is five pages however many proposals were compared
        for i, (index, item) in enumerate(ordered[:2 if len(ordered) <= 2 else 1]):
            self.receipt(item, index, M + i * 162, 89, 150)
        if len(ordered) > 2:
            self.other_costs(ordered[1:], M + 162, 89, 150)
        if not receipts:
            self.paragraph("There is no proposed transaction in this analysis.", M, 115, 298)
        self.cost_notes(M + 324, 97.5, 216)
        self.gross_net()
        self.history_summary()
        self.finish()

    def cost_notes(self, x, top, width):
        self.heading("Cost of not switching", x, top)
        ci = self.strategies.get("CI", {}).get("day1_charges") or {}
        entered_fees = sum(row["current_market_value"] * row[key] for row in self.current
                           for key in ("advisory_fee", "expense_ratio")
                           if number(row.get(key)) and number(row.get("current_market_value")))
        messages = [f"Fund and advisory fees on the current portfolio are about <b>{money(entered_fees)} a year</b>."] if entered_fees else []
        if number(ci.get("total")):
            messages.append(f"Keeping the current portfolio costs <b>{money(ci['total'])}</b> on day one.")
        self.paragraph(" ".join(messages) or "The current portfolio's costs are unavailable.", x, top + 6, width, 7.9, leading=12)
        self.heading("What to check before switching", x, 159)
        charges = self.charges
        risk = self.series.get("window_metrics") or {}
        ci_risk = risk.get("CI", {}).get("max_drawdown")
        pi_risk = risk.get("PI", {}).get("max_drawdown")
        drawdown = (f"The worst fall in the shared history was {pct(ci_risk)} for the current portfolio and {pct(pi_risk)} "
                    "for the proposal." if number(ci_risk) and number(pi_risk) else "The worst past fall could not be compared: one side has no price history.")
        tradeoffs = [
            ("Tax on selling.", f"Selling triggers {money(charges['tax_capital_gains_tax'])} of capital gains tax on day one. Confirm the cost basis."
             if number(charges.get("tax_capital_gains_tax")) else "Confirm the cost basis: the tax on selling depends on it."),
            ("Exit charges.", f"Exit and surrender charges come to {money(charges['exit_and_surrender'])}. Confirm them with the provider."
             if number(charges.get("exit_and_surrender")) else "Confirm any exit or surrender charge with the provider."),
            ("Risk.", drawdown),
        ]
        y = 165
        for label, detail in tradeoffs:
            self.rule(x, y, x + width)
            intro = f'<font name="{ITALIC}" size="10.5">{label}</font>'
            height = self.paragraph(intro + " " + safe(detail, 160), x, y + 5, width, 7.2, leading=10)
            y += height + 10
        self.rule(x, y, x + width)

    def gross_net(self):
        final_age = self.checkpoints[-1][0] if self.checkpoints else None
        age = comparison_age([{"checkpoints": self.base.get("comparison")}], final_age)
        checkpoint = dict(self.checkpoints).get(age, {})
        self.heading(f"Wealth at age {age}, before and after fees and tax" if age is not None else "Wealth before and after fees and tax", M, 309)
        if age is None:
            self.paragraph("Before-tax and after-tax wealth were not available.", M, 325, BODY, color=MUTED)
            return
        self.paragraph("Dashed outline: before fees and tax. Light bar: after fees and tax paid along the way. Solid bar: after the tax still due if cashed out.",
                       M, 325, 261, 7, color=MUTED)
        self.paragraph("Yearly return: before fees and tax, then after.", M + 280, 325, 260, 7, color=MUTED)
        portfolios = [(self.strategies.get("CI", {}), "Today's portfolio", GREY, LIGHT_LINE),
                      (self.strategies.get("PI", {}), "As proposed", AMBER, TAN)]
        other = self.other_cases.get(self.base_name, {}).get("strategy")
        if other:
            portfolios.append((other, "Other proposal", BLUE, PALE))
        rows = [(dict(age_rows(s.get("ages"))).get(age, {}), label, color, tint) for s, label, color, tint in portfolios]
        cap = max([1, *(row[key] for row, _, _, _ in rows for key in ("gross_wealth", "wealth", "after_tax_wealth")
                        if number(row.get(key)))])
        for i, (row, label, color, tint) in enumerate(rows):
            y = 358.1 + i * 24
            self.text(label, M, y, 7.2, BOLD)
            x = 103.5
            for key, fill in (("wealth", tint), ("after_tax_wealth", color)):
                if number(row.get(key)) and row[key] > 0:
                    self.rect(x, y - 8, row[key] / cap * 113, 10, fill, radius=1)
            gross = row.get("gross_wealth")
            if number(gross):
                end = x + max(0, gross) / cap * 113
                for a, b, c, d in ((x, y - 8, end, y - 8), (end, y - 8, end, y + 2),
                                   (end, y + 2, x, y + 2), (x, y + 2, x, y - 8)):
                    self.rule(a, b, c, d, color, dash=(2, 1))
            self.text(money(row.get("after_tax_wealth"), compact=True), x + 119, y, 8, BOLD)
            if number(gross):
                self.text(money(gross, compact=True) + " before fees and tax", x + 119, y + 8, 5.8, color=MUTED)
            y = 352.5 + i * 19.5
            self.text(label, M + 280, y, 7.9, BOLD)
            self.dot(M + 387, y - 3, 3.4, color)
            self.rule(M + 391, y - 3, M + 418, color=color)
            self.dot(M + 422, y - 3, 3.4, PAPER, color)
            gross_rate, net_rate = row.get("gross_annualised_return"), row.get("annualised_return_after_costs")
            rate = lambda value: f"{value:.2%}" if number(value) else "—"
            self.text(f"{rate(gross_rate)} → {rate(net_rate)}", 466, y, 8.6, BOLD)
        delta = checkpoint.get("difference_after_tax")
        copy = (f"At age {age} the proposal leaves {money(abs(delta))} "
                f"{'more' if delta > 0 else 'less'} than the current portfolio, after every cost and tax (steady {safe(self.base_name, 20)}-case growth)."
                if number(delta) and delta != 0 else
                f"Both portfolios are worth the same at age {age}." if delta == 0 else
                "The difference at the last age was not available.")
        self.callout("Bottom line.", copy, 431.5, 493)

    def history_summary(self):
        self.heading("The past record", M, 512.25)
        timeline = self.series.get("dates") or []
        if timeline:
            basis = str(self.series.get("return_basis") or "unavailable").replace("_", " ")
            self.text(f"{timeline[0]} to {timeline[-1]}", 118, 512.25, 7.5, color=MUTED)
            self.paragraph(f"<b>Yearly return</b> of each portfolio over the same dates ({safe(basis, 45)}).",
                           M, 520.5, 260, 7, color=MUTED)
            rows = []
            for label, key in WINDOWS:
                window = self.series if key == "max" else (self.series.get("windows") or {}).get(key, {})
                stats = window.get("window_metrics") or {}
                rows.append((label, pct(stats.get("CI", {}).get("cagr")), pct(stats.get("PI", {}).get("cagr"))))
            stats = self.series.get("window_metrics") or {}
            for label, key in (("Ups and downs (volatility), whole period", "volatility"), ("Worst fall, whole period", "max_drawdown")):
                rows.append((label, pct(stats.get("CI", {}).get(key)), pct(stats.get("PI", {}).get(key))))
            self.table([("Period", 133), ("Current", 65), ("Proposed", 66)], rows, M, 543, size=6.7, min_row=14.4)
        else:
            self.paragraph(safe(self.history.get("error") or "No shared price history was available."), M, 532, 265, 8.1)
        yearly = self.replay.get("yearly") or {}
        summary = yearly.get("summary") or {}
        x = M + 280
        if summary:
            self.paragraph(f"<b>If the switch had been made on {safe(self.replay.get('start'), 12)}:</b> value on "
                           f"{safe(self.replay.get('end'), 12)}, after tax.", x, 520.5, 260, 7, color=MUTED)
            values = [(summary.get("CI", {}).get("after_tax"), "Today's portfolio", GREY),
                      (summary.get("PI", {}).get("after_tax"), "As proposed", AMBER)]
            other = (self.other.get("replay_summary") or {}).get("PI", {}).get("after_tax")
            if number(other):
                values.insert(1, (other, "Other proposal", BLUE))
            cap = max([1, *(v for v, _, _ in values if number(v))])
            for i, (value, label, color) in enumerate(values):
                y = 554.5 + i * 18
                self.text(label, x, y, 8, BOLD)
                if number(value) and value > 0:
                    self.rect(x + 87, y - 8, value / cap * 106, 10, color, radius=1)
                self.text(money(value, compact=True), x + 200, y, 8.2, BOLD)
            dates = [r for r in self.replay.get("later_switch") or [] if number(r.get("pi_after_tax")) and number(r.get("ci_after_tax"))]
            note = (f"Switching at each of {len(dates)} past year-ends instead, the proposal ended ahead "
                    f"{sum(r['pi_after_tax'] > r['ci_after_tax'] for r in dates)} times." if dates else
                    f"The proposal was ahead at {safe(summary.get('pi_ahead'))} of {safe(summary.get('periods'))} year-ends.")
            self.paragraph(note, x, 602.5, 260, 6.5, color=MUTED)
        else:
            self.heading("If the switch had been made in the past", x, 519.75)
            self.paragraph(safe(yearly.get("unavailable") or self.replay.get("error") or "The past-switch replay was not available."),
                           x, 532, 260, 8.1)
        self.callout("Why the past record and the outlook can differ.", "The past record replays what markets actually did. "
                     "The outlook uses assumed growth rates, with spending and taxes taken out each year. A holding with no "
                     "price history grows at the assumed rate in both.", 662.5, 723.5, colors.HexColor("#9A6608"))

    def decision_notes(self, items, x, top, width, marks, color):
        for item, mark in zip(items, marks):
            self.ordinal(mark, x, top + 7.25, 10.5, color)
            height = self.paragraph(safe(item, 160), x + 13.5, top, width - 13.5, 6.9, color=MUTED)
            top += height + 9
            self.rule(x, top - 4, x + width)

    def decision_chart(self):
        self.heading("How the result changes with market growth", M, 304.5)
        if not self.alternatives:
            self.paragraph("No proposed moves were supplied.", M, 314, 313)
            return
        choices = sorted(self.decision_choices())
        final_age = self.checkpoints[-1][0] if self.checkpoints else None
        age = comparison_age([item for _, item in choices], final_age, all_scenarios=True)
        paths = []
        rates = {}
        for index, item in choices:
            _, color = self.verdict_style(item.get("verdict"))
            color = BLUE if item.get("selected") else color
            points = {}
            for case in item.get("outcomes") or []:
                rate = case.get("rate")
                score = dict(age_rows(case.get("checkpoints"))).get(age, {}).get("difference_after_tax")
                if number(rate) and number(score):
                    points[rate] = score
                    rates[rate] = case.get("scenario")
            paths.append((index, sorted(points.items()), color))
        subtitle = (f"Difference from the current portfolio{f' at age {age}' if age is not None else ''}, after tax, at each assumed stock growth rate. "
                    + (f"Age {age} is the last age at which the cases differ." if age and final_age and age < final_age
                       else "Small differences are stretched so they stay visible."))
        self.paragraph(subtitle, M, 310, 314, 7, color=MUTED, leading=10)
        self.rule(373.5, 296.25, 576, color=INK, weight=.75)
        for j, (index, item) in enumerate(choices):
            x, top, width = 373.5, 296.25 + j * 57.5, 202.5
            label, color = self.verdict_style(item.get("verdict"))
            color = BLUE if item.get("selected") else color
            if j:
                self.rule(x, top, x + width)
            self.ordinal(index, x, top + 21, 18, color)
            used = self.paragraph(safe(item.get("name"), 74), x + 25.5, top + 6, width - 28, 7.8, BOLD, leading=10.2)
            stats = item.get("base_verdict") or {}
            gain = stats.get("typical_gain")
            detail = (f"{label}. Middle after-tax difference across the simulated markets, {safe(self.base_name, 20)} case: "
                      f"<b>{money(gain, signed=True, compact=True)}</b>." if number(gain)
                      else f"{label}. The after-tax difference was not available.")
            self.paragraph(detail, x + 25.5, top + used + 9, width - 28, 7, leading=9.3)
        if not rates:
            self.paragraph("The market-case comparison was not available.", M, 333, 300, 7.4)
            return
        left, right, top, bottom = 70, 341, 354, 474
        min_rate, max_rate = min(rates), max(rates)
        x_at = lambda rate: (left + right) / 2 if min_rate == max_rate else left + (rate - min_rate) / (max_rate - min_rate) * (right - left)
        amounts = [value for _, points, _ in paths for _, value in points]
        bound = max(1, max(abs(v) for v in amounts))
        knee = max(1, 10 ** floor(log10(bound) - 1))
        limit = asinh(bound / knee)
        y_at = lambda value: top + (bottom - top) * (1 - asinh(value / knee) / limit) / 2
        levels = [0, *[sign * val for val in (knee, 10 * knee, 100 * knee) if val <= bound for sign in (-1, 1)]]
        for val in levels:
            y = y_at(val)
            self.rule(left, y, right, color=LINE if val else INK)
            self.text(money(val, signed=True, compact=True, trim=True), left - 5, y + 2, 6.5, color=AXIS, align="right")
        for i, (rate, name) in enumerate(sorted(rates.items())):
            x = x_at(rate)
            self.rule(x, top - 2, x, bottom, color=INK, dash=(2, 2))
            align = "left" if i == 0 and len(rates) > 1 else "right" if i == len(rates) - 1 and len(rates) > 1 else "center"
            self.text(clipped(name, 14), x, 347, 6.5, color=AXIS, align=align)
            self.text(pct(rate), x, 486, 6.5, color=AXIS, align=align)
        end_markers = []
        for index, points, color in paths:
            for (a, v), (b, w) in zip(points, points[1:]):
                self.rule(x_at(a), y_at(v), x_at(b), y_at(w), color, 1.9)
            for rate, value in points:
                self.dot(x_at(rate), y_at(value), 2.35, color, PAPER)
            if points:
                end_markers.append((y_at(points[-1][1]), index, color))
        previous = top - 14
        for y, index, color in sorted(end_markers):
            badge_y = max(y, previous + 14)
            if abs(y - badge_y) > 3:
                self.rule(right, y, right + 4, badge_y, color)
            self.ordinal(index, right + 5, badge_y + 4, 14, color)
            previous = badge_y

    def decision(self):
        self.page(5, "The recommendation, and what would change it")
        self.rule(M, 89, 576, color=INK, weight=1.25)
        self.heading("Recommendation", M, 104.25)
        self.text("The advisor checks the inputs and makes the final decision.", 576, 104.25, 7, color=MUTED, align="right")
        shown = self.decision_choices()
        end_age = self.checkpoints[-1][0] if self.checkpoints else None
        display_age = comparison_age([item for _, item in shown], end_age)
        for j, (index, item) in enumerate(shown):
            y = 111 + j * 38
            label, color = self.verdict_style(item.get("verdict"))
            self.rule(M, y, 576)
            self.ordinal(index, M, y + 24.75, 24)
            self.text(label, 69, y + 24.75, 18, ITALIC, color)
            self.rule(69, y + 31, 69 + pdfmetrics.stringWidth(label, ITALIC, 18), color=color, weight=1.25)
            self.title(clipped(item.get("name"), 78), 189, y + 24.75, 302, 16.5)
            point = dict(age_rows(item.get("checkpoints"))).get(display_age)
            if point and number(point.get("difference_after_tax")):
                detail = f"{money(point['difference_after_tax'], signed=True, compact=True)} at age {display_age}, steady {self.base_name} growth"
                self.title(detail, 576, y + 24, 84, 6.4, BODY_FONT, MUTED, align="right")
        if len(shown) == 1:   # one proposal leaves room to say why, in the simulation's own words
            reasons = [r for r in (self.mc.get(self.base_name) or {}).get("reasons") or [] if isinstance(r, str)][:3]
            top = 160
            for reason in reasons:
                self.dot(72, top + 6, 1.6, MUTED)
                top += self.paragraph(safe(reason, 210), 80, top, 470, 7.6, leading=10.5) + 5
        if not shown:
            self.paragraph("There are no proposals to review.", M, 122, BODY, 10)
        elif len(self.alternatives) > len(shown):
            self.text("The other proposals are on the Verdict and Costs pages.", 576, 230, 6.4, color=MUTED, align="right")
        steps = [
            ("Before acting: confirm the costs", "Check the cost basis, purchase fees and any exit or surrender charge with the provider."),
            ("Plan for a poor market", "Agree which spending would be cut if markets fall early in retirement."),
            ("Review every year", "Run this again when balances, spending, fees or tax rules change."),
        ]
        width = BODY / 3
        self.rule(M, 234.5, 576, color=INK, weight=.75)
        for i, (title, note) in enumerate(steps):
            x = M + i * width
            if i:
                self.rule(x, 235, x, 283)
                x += 11
            self.text(title, x, 249, 7.8, BOLD)
            self.paragraph(note, x, 253, width - 22, 6.9, leading=9.75)
        self.decision_chart()
        flags = (self.series.get("unpriced_costs") or {}).get("PI") or []
        notes = self.strategies.get("PI", {}).get("notes") or []
        issues = [r["message"] for r in self.history.get("issues") or [] if r.get("message")]
        warnings = list(dict.fromkeys([*flags, *notes, *issues]))
        sources = sorted({str(h["source"]) for side in ("current", "proposed") for h in self.replay.get(side) or [] if h.get("source")})
        history_notes = self.history.get("notes") or []
        methods = [
            "Day one: sell, pay the tax and charges, and reinvest what is left.",
            "Each year: grow every holding, then take out fees, taxes and spending.",
            f"Compare what is left after tax, and how often spending is covered to age {self.horizon}.",
        ]
        reference = [f"Price history used: {s}" for s in sources[:3]] or ["No price history source was recorded for this run."]
        if history_notes:
            reference.append(history_notes[0])
        limits = ["Markets may do better or worse than any case shown. Past returns do not guarantee future ones.",
                  "Check the cost basis, fees and any lock-up on the money before acting.", *warnings[:2]]
        if len(warnings) > 2:
            limits.append("The results page lists the remaining notes.")
        columns = (("How the numbers were worked out", methods, range(1, 7), BLUE),
                   ("Data and sources", reference, [f"[{i}]" for i in range(1, 7)], MUTED),
                   ("Limits", limits, "abcdef", RED))
        for i, (title, items, marks, color) in enumerate(columns):
            x = M + i * 185
            self.rule(x, 504, x + 170, color=INK, weight=.75)
            self.heading(title, x, 518.25)
            self.decision_notes(items, x, 526.75, 170, marks, color)
        for x, wide, title in ((M, 205, "Advisor review"), (258, 94, "Date"), (371, 205, "Client acknowledgement")):
            self.rule(x, 735.5, x + wide, color=INK)
            self.text(title, x, 742, 6.4, color=MUTED)

    def decision_choices(self):
        choices = list(enumerate(self.alternatives, 1))
        selected = next((pair for pair in choices if pair[1].get("selected")), None)
        order = {"Switch": 0, "Leans switch": 1, "Needs cost basis": 2, "Leans keep": 3, "Keep": 4}
        choices.sort(key=lambda pair: (order.get(pair[1].get("verdict"), 3), pair[0]))
        if selected and selected not in choices[:3]:
            return sorted([*choices[:2], selected], key=choices.index)
        return choices[:3]


def build_proposal(payload: dict) -> bytes:
    if not isinstance(payload, dict) or not isinstance(payload.get("client"), dict):
        raise ValueError("A completed client analysis is required.")
    holdings = payload.get("current_holdings")
    if not isinstance(holdings, list) or not holdings or not all(isinstance(h, dict) for h in holdings):
        raise ValueError("The completed analysis must include current holdings.")
    if not isinstance(payload.get("historical"), dict) or not isinstance(payload.get("comparison"), dict):
        raise ValueError("Generate the proposal from the completed dashboard analysis.")
    output = BytesIO()
    report = Proposal(payload, output)
    # reading order: the answer, the client and the trades, what it costs, what it buys, the decision
    for draw in (report.summary, report.brief):
        draw()
        report.finish()
    report.costs_and_history()
    report.futures()
    report.finish()
    report.decision()
    report.finish()
    report.c.save()
    return output.getvalue()
