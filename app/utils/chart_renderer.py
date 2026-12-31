"""Draws the Telegram bot's image cards.

Each card is laid out as SVG and rasterised by resvg (a self-contained wheel: no
browser, no system libraries), with the Outfit font bundled in app/assets/fonts.
The font has Latin glyphs only, so riel amounts are written "9,780 riel" here
rather than with the riel sign.
"""
import io
from datetime import datetime
from html import escape
from pathlib import Path
from typing import List, Optional, Tuple

import pytz

from app.services.markets import format_qty, money_precision, quantize_money

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"

WIDTH = 540
PAD = 24
INNER = WIDTH - 2 * PAD
SCALE = 2

BG, PANEL, LINE = "#0a1020", "#121b2f", "#1f2a40"
INK, MUTED, ACCENT = "#f2f5fa", "#93a0b5", "#7fb0ff"
UP, DOWN = "#2fd096", "#ff6b81"

COMPANY_NAMES = {
    "ABC": "ACLEDA Bank",
    "BVS": "Borey Vimean Samnang",
    "CGSM": "Cambodia Grand Sunrise Mall",
    "DBDE": "DBD Engineering",
    "GTI": "Grand Twins International",
    "JSL": "JS Land",
    "MJQE": "Mengly J. Quach Education",
    "PAS": "Sihanoukville Autonomous Port",
    "PCG": "Picasso City Garden",
    "PEPC": "Pestech (Cambodia)",
    "PPAP": "Phnom Penh Autonomous Port",
    "PPSP": "Phnom Penh SEZ",
    "PWSA": "Phnom Penh Water Supply Authority",
}


def _tone(value) -> str:
    return UP if value > 0 else DOWN if value < 0 else MUTED


def _money(value, currency: str = "KHR", sign: bool = False, unit: bool = True) -> str:
    cur = (currency or "KHR").upper()
    amount = quantize_money(value, cur)
    num = f"{abs(amount):,.{money_precision(cur)}f}"
    prefix = "-" if amount < 0 else "+" if sign and amount > 0 else ""
    if cur == "USD":
        return f"{prefix}${num}"
    return f"{prefix}{num}" + ((" riel" if cur == "KHR" else f" {cur}") if unit else "")


def _short_money(value) -> str:
    for size, suffix in ((1e9, "B"), (1e6, "M")):
        if value >= size:
            return f"{value / size:,.1f}{suffix} riel"
    return f"{value:,.0f} riel"


def _change_pct(stock: dict) -> float:
    change = float(stock.get("change") or 0)
    previous = float(stock.get("price") or 0) - change
    return change / previous * 100 if previous else 0.0


def _symbol(value) -> str:
    text = str(value or "?").upper()
    return text if len(text) <= 12 else text[:11] + "…"


class _Canvas:
    def __init__(self):
        self.parts: List[str] = []

    def add(self, markup: str) -> None:
        self.parts.append(markup)

    def text(self, x, y, value, size, color=INK, weight=500, anchor="start") -> None:
        """`y` is the baseline."""
        self.add(f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size:.1f}" font-weight="{weight}" '
                 f'fill="{color}" text-anchor="{anchor}">{escape(str(value))}</text>')

    def rect(self, x, y, w, h, color, radius=0) -> None:
        self.add(f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{radius}" fill="{color}"/>')

    def rule(self, y, x1=PAD, x2=WIDTH - PAD) -> None:
        self.add(f'<path d="M{x1} {y:.1f}H{x2}" stroke="{LINE}" stroke-width="1"/>')

    def arrow(self, x, y, value, size=5.5) -> None:
        """Up/down triangle, or a dash when unchanged, centred on (x, y)."""
        if value > 0:
            d = f"M{x - size} {y + size * .8}H{x + size}L{x} {y - size * .9}Z"
        elif value < 0:
            d = f"M{x - size} {y - size * .8}H{x + size}L{x} {y + size * .9}Z"
        else:
            d = f"M{x - size} {y - 1}h{2 * size}v2h{-2 * size}Z"
        self.add(f'<path d="{d}" fill="{_tone(value)}"/>')

    def trend(self, x, y, w, h, values, stroke=2.0, fill=False) -> None:
        low, high = min(values), max(values)
        span = (high - low) or 1
        points = [(x + w * i / (len(values) - 1), y + h * (1 - (v - low) / span)) for i, v in enumerate(values)]
        path = "M" + "L".join(f"{px:.1f} {py:.1f}" for px, py in points)
        if fill:
            base = y + h + 12
            self.add(f'<linearGradient id="fade" x1="0" y1="0" x2="0" y2="1"><stop stop-color="{ACCENT}" '
                     f'stop-opacity=".28"/><stop offset="1" stop-color="{ACCENT}" stop-opacity="0"/></linearGradient>'
                     f'<path d="{path}L{x + w} {base}L{x} {base}Z" fill="url(#fade)"/>')
        self.add(f'<path d="{path}" fill="none" stroke="{ACCENT}" stroke-width="{stroke}" stroke-linejoin="round"/>')
        if fill:
            px, py = points[-1]
            self.add(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="6" fill="{ACCENT}" stroke="{BG}" stroke-width="3"/>')

    def stats(self, y, items: List[Tuple[str, str, str]]) -> None:
        """Evenly spaced (label, value, color) columns."""
        step = INNER / len(items)
        for i, (label, value, color) in enumerate(items):
            self.text(PAD + i * step, y, label, 13, MUTED, 400)
            self.text(PAD + i * step, y + 23, value, 17, color, 600)

    def footer(self, y, note="") -> None:
        self.text(PAD, y, note, 13, MUTED, 400)
        self.text(WIDTH - PAD, y, "CamPulse", 15, ACCENT, 700, "end")

    def png(self, height) -> io.BytesIO:
        # Imported on first use so the app can start serving before loading it.
        import resvg_py
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height:.0f}" '
               f'font-family="Outfit"><rect width="100%" height="100%" fill="{BG}"/>{"".join(self.parts)}</svg>')
        return io.BytesIO(bytes(resvg_py.svg_to_bytes(
            svg_string=svg, zoom=SCALE, skip_system_fonts=True, font_family="Outfit",
            font_files=[str(p) for p in sorted(FONT_DIR.glob("*.ttf"))],
        )))


class ChartRenderer:
    def __init__(self, tz_name: str = "Asia/Phnom_Penh"):
        self.tz = pytz.timezone(tz_name)

    # --- Shared pieces ---

    def _now(self) -> str:
        return datetime.now(self.tz).strftime("%d %b %Y, %H:%M")

    def _price_time(self, stocks: list) -> str:
        """When the prices were read from the market; blank when unknown, so old
        prices are never stamped with the current time."""
        for stock in stocks:
            try:
                read_at = datetime.fromisoformat(stock["updated_at"].replace("Z", "+00:00"))
                return read_at.astimezone(self.tz).strftime("%d %b %Y, %H:%M")
            except (KeyError, AttributeError, ValueError):
                continue
        return ""

    def _header(self, c: _Canvas, title: str, subtitle: str = "", right: str = "") -> None:
        c.text(PAD, 50, title, 27, INK, 700)
        c.text(PAD, 74, subtitle, 14, MUTED, 400)
        c.text(WIDTH - PAD, 48, right, 14, MUTED, 400, "end")

    def _market_header(self, c: _Canvas, title: str, stocks: list) -> None:
        self._header(c, title, self._price_time(stocks))
        changes = [float(s.get("change") or 0) for s in stocks]
        x = WIDTH - PAD
        for label, count, color in (("down", sum(v < 0 for v in changes), DOWN),
                                    ("flat", sum(v == 0 for v in changes), MUTED),
                                    ("up", sum(v > 0 for v in changes), UP)):
            c.text(x, 47, count, 22, color, 700, "end")
            c.text(x, 65, label, 12, MUTED, 400, "end")
            x -= 46

    # --- Market cards ---

    def price_card(self, ticker: str, price: float, change: float, series: Optional[list] = None,
                   volume: Optional[int] = None, updated_at: Optional[str] = None) -> io.BytesIO:
        c = _Canvas()
        ticker = _symbol(ticker)
        self._header(c, ticker, COMPANY_NAMES.get(ticker, "CSX"), self._price_time([{"updated_at": updated_at}]))
        c.add(f'<text x="{PAD}" y="140" font-size="62" font-weight="700" fill="{INK}">{price:,.0f}'
              f'<tspan dx="10" font-size="30" font-weight="500" fill="{MUTED}">riel</tspan></text>')
        pct = _change_pct({"price": price, "change": change})
        c.arrow(PAD + 8, 170, change, 8)
        c.text(PAD + 26, 177, f"{abs(change):,.0f} ({pct:+.2f}%) today", 21, _tone(change), 600)
        y = 200

        series = list(series or [])[-30:]
        stats = []
        if len(series) > 1:
            c.trend(PAD, y + 10, INNER, 150, series, 3, fill=True)
            y += 190
            stats += [("Recent high", f"{max(series):,.0f}", INK), ("Recent low", f"{min(series):,.0f}", INK)]
        if volume is not None:
            stats += [("Shares traded", f"{volume:,}", INK), ("Value traded", _short_money(volume * price), INK)]
        if stats:
            c.rule(y)
            c.stats(y + 28, stats)
            y += 62
        c.footer(y + 28, f"Line: last {len(series)} saved daily prices" if len(series) > 1 else "")
        return c.png(y + 48)

    def all_stocks_card(self, stocks: list, sparklines: Optional[dict] = None) -> io.BytesIO:
        """Market board: every stock, best performer first."""
        sparklines = sparklines or {}
        stocks = sorted(stocks, key=_change_pct, reverse=True)
        c = _Canvas()
        self._market_header(c, "CSX Market", stocks)
        row, top = 47, 94
        c.rect(PAD, top, INNER, len(stocks) * row + 8, PANEL, 16)
        for i, stock in enumerate(stocks):
            mid = top + 4 + i * row + row / 2
            change = float(stock.get("change") or 0)
            if i:
                c.rule(mid - row / 2, PAD + 18, WIDTH - PAD - 18)
            c.text(PAD + 18, mid + 6, _symbol(stock.get("ticker")), 18, INK, 600)
            series = (sparklines.get(stock.get("ticker")) or [])[-30:]
            if len(series) > 1:
                c.trend(PAD + 110, mid - 11, 120, 22, series)
            c.text(WIDTH - PAD - 122, mid + 6, f"{float(stock.get('price') or 0):,.0f}", 18, INK, 600, "end")
            c.arrow(WIDTH - PAD - 94, mid, change)
            c.text(WIDTH - PAD - 18, mid + 6, f"{abs(_change_pct(stock)):.2f}%", 17, _tone(change), 600, "end")
        bottom = top + len(stocks) * row + 8
        c.footer(bottom + 32, "Prices in riel. Blue line: last 30 saved daily prices")
        return c.png(bottom + 52)

    def heatmap_card(self, stocks: list) -> io.BytesIO:
        """Treemap: colour is today's change, area grows with the value traded today."""
        c = _Canvas()
        self._market_header(c, "CSX Heat Map", stocks)
        # Square root, with a floor, keeps thinly traded stocks big enough to read.
        weights = [(float(s.get("price") or 0) * (s.get("volume") or 0)) ** 0.5 for s in stocks]
        largest = max(weights, default=0)
        cells = [(s, max(w, 0.24 * largest) if largest else 1.0) for s, w in zip(stocks, weights)]
        top, height = 94, 520
        for stock, x, y, w, h in _treemap(cells, PAD, top, INNER + 4, height):
            pct = _change_pct(stock)
            w, h = w - 4, h - 4
            c.rect(x, y, w, h, _heat(pct), 8)
            size = max(13, min(34, w / 4.2, h / 3.4))
            lines = [(_symbol(stock.get("ticker")), size, 700)]
            if h > 42:
                lines.append((f"{pct:+.2f}%", max(12, size * .58), 600))
            if h > 80 and w > 80:
                lines.append((f"{float(stock.get('price') or 0):,.0f} riel", max(12, size * .5), 400))
            baseline = y + (h - sum(s * 1.2 for _, s, _ in lines)) / 2
            for value, s, weight in lines:
                c.text(x + w / 2, baseline + s * .95, value, s, INK, weight, "middle")
                baseline += s * 1.2
        y = top + height + 10
        step = (INNER + 4) / 5
        for i, pct in enumerate((-2.5, -1.2, 0, 1.2, 2.5)):
            c.rect(PAD + i * step, y, step - 4, 24, _heat(pct), 5)
            c.text(PAD + i * step + (step - 4) / 2, y + 16.5, f"{pct:+.1f}%" if pct else "0%", 12, INK, 500, "middle")
        c.footer(y + 56, "Bigger box: more riel traded today" if largest else "Color shows today's change")
        return c.png(y + 76)

    # --- Personal cards ---

    def trade_card(self, ticker: str, side: str, price, qty: int, commission, seq: int,
                   currency: str = "KHR") -> io.BytesIO:
        c = _Canvas()
        is_buy = side.upper() == "BUY"
        self._header(c, f"{'Buy' if is_buy else 'Sell'} recorded", self._now())
        c.text(PAD, 128, _symbol(ticker), 44, INK, 700)
        c.text(WIDTH - PAD, 126, f"{format_qty(qty)} shares", 24, UP if is_buy else DOWN, 600, "end")
        y = 156
        for label, value in (("Price", _money(price, currency)), ("Total value", _money(price * qty, currency)),
                             ("Commission", _money(commission, currency)), ("Order", f"#{seq}")):
            c.rule(y)
            c.text(PAD, y + 30, label, 17, MUTED, 400)
            c.text(WIDTH - PAD, y + 30, value, 18, INK, 600, "end")
            y += 47
        c.footer(y + 22)
        return c.png(y + 42)

    def position_card(self, ticker: str, pos: dict, currency: str = "KHR") -> io.BytesIO:
        c = _Canvas()
        self._header(c, f"{_symbol(ticker)} position", self._now())
        bought, sold = pos.get("totalBoughtQty", 0), pos.get("totalSoldQty", 0)
        sold_pct = float(pos.get("soldPercent", 0))
        c.add(f'<text x="{PAD}" y="136" font-size="50" font-weight="700" fill="{INK}">{format_qty(pos.get("remainingQty", 0))}'
              f'<tspan dx="10" font-size="24" font-weight="500" fill="{MUTED}">shares held</tspan></text>')
        c.rect(PAD, 158, INNER, 10, LINE, 5)
        if sold_pct > 0:
            c.rect(PAD, 158, max(10, INNER * min(sold_pct, 100) / 100), 10, ACCENT, 5)
        c.stats(200, [("Bought", format_qty(bought), INK), ("Sold", format_qty(sold), INK), ("Sold share", f"{sold_pct:.1f}%", INK)])
        lots = [lot for lot in pos.get("remainingLots", []) if lot.get("qtyOpen", 0) > 0]
        y = 262
        c.text(PAD, y, "Open lots, cheapest first" if lots else "No open lots", 16, INK, 600)
        y = self._table(c, y + 14, [
            [(f"#{lot['seq']}", MUTED), (f"{format_qty(lot['qtyOpen'])} shares", INK), (_money(lot["price"], currency), INK)]
            for lot in lots], 8)
        c.footer(y + 30)
        return c.png(y + 50)

    def portfolio_card(self, uid: str, rows: list) -> io.BytesIO:
        c = _Canvas()
        self._header(c, "Portfolio", self._now())
        # Riel and dollars are never added together.
        totals: dict = {}
        for r in rows:
            cur = r.get("currency") or "KHR"
            totals[cur] = totals.get(cur, 0) + r.get("realisedPnl", 0) + r.get("unrealisedPnl", 0)
        y = 106
        c.text(PAD, y, "Total profit / loss", 14, MUTED, 400)
        for cur, total in sorted(totals.items()):
            y += 42
            c.text(PAD, y, _money(total, cur, sign=True), 36, _tone(total), 700)
        y += 22
        held = [r for r in rows if r.get("remainingQty", 0) > 0]
        shown = held[:15]
        if shown:
            row = 60
            c.rect(PAD, y, INNER, len(shown) * row + 8, PANEL, 16)
            for i, r in enumerate(shown):
                cur, top = r.get("currency") or "KHR", y + 4 + i * row
                price, cost, pnl = r.get("lastPrice"), r.get("avgCostRemaining"), r.get("unrealisedPnl", 0)
                if i:
                    c.rule(top, PAD + 18, WIDTH - PAD - 18)
                c.text(PAD + 18, top + 27, _symbol(r.get("ticker")), 18, INK, 600)
                bought_at = f" at {_money(cost, cur, unit=False)}" if cost else ""
                c.text(PAD + 18, top + 47, f"{format_qty(r['remainingQty'])}{bought_at}", 14, MUTED, 400)
                c.text(PAD + 300, top + 27, _money(price, cur, unit=False) if price is not None else "No price",
                       17, INK, 600, "end")
                if price is not None:
                    c.text(PAD + 300, top + 47, "price now", 13, MUTED, 400, "end")
                    c.text(WIDTH - PAD - 18, top + 27, _money(pnl, cur, sign=True, unit=False), 17, _tone(pnl), 600, "end")
                    c.text(WIDTH - PAD - 18, top + 47, f"{r.get('unrealisedPnlPercent', 0):+.2f}%", 14, _tone(pnl), 500, "end")
            y += len(shown) * row + 8
        else:
            c.text(PAD, y + 12, "No open positions", 17, INK, 500)
            y += 20
        hidden, closed = len(held) - len(shown), len(rows) - len(held)
        notes = ([f"{hidden} more not shown"] if hidden else []) + ([f"Total includes {closed} sold out"] if closed else [])
        c.footer(y + 32, ". ".join(notes))
        return c.png(y + 52)

    def stock_detail_card(self, ticker: str, buys: list, sells: list, allocs: list, summary: dict,
                          currency: str = "KHR") -> io.BytesIO:
        c = _Canvas()
        ticker = _symbol(ticker)
        self._header(c, ticker, COMPANY_NAMES.get(ticker, "Trade details"), self._now())
        pnl = summary.get("realisedPnl", 0)
        c.text(PAD, 108, "Realised profit / loss", 14, MUTED, 400)
        c.text(PAD, 148, _money(pnl, currency, sign=True), 36, _tone(pnl), 700)
        c.stats(182, [("Bought", format_qty(summary.get('totalBought', 0)), INK), ("Sold", format_qty(summary.get('totalSold', 0)), INK),
                      ("Left", format_qty(summary.get('remaining', 0)), INK)])
        y = 246
        c.text(PAD, y, "Buys, cheapest first", 16, INK, 600)
        y = self._table(c, y + 14, [
            [(f"#{b.get('seq', '?')}", MUTED), (f"{format_qty(b.get('qty', 0))} at {_money(b.get('price', 0), currency, unit=False)}", INK),
             (f"{format_qty(b['remaining'])} left", INK) if b.get("remaining", 0) > 0 else ("Sold", MUTED)]
            for b in buys], 8)
        if sells:
            y += 38
            c.text(PAD, y, "Sells", 16, INK, 600)
            y = self._table(c, y + 14, [
                [(f"#{s.get('seq', '?')}", MUTED), (f"{format_qty(s.get('qty', 0))} at {_money(s.get('price', 0), currency, unit=False)}", INK),
                 (_money(s.get("pnl", 0), currency, sign=True, unit=False), _tone(s.get("pnl", 0)))]
                for s in sells], 8, notes=[self._matched(s.get("matched", []), currency) for s in sells])
        c.footer(y + 32)
        return c.png(y + 52)

    @staticmethod
    def _matched(matched: list, currency: str) -> str:
        if not matched:
            return ""
        text = ", ".join(f"#{m.get('buySeq', '?')} ({format_qty(m.get('qty', 0))} at {_money(m.get('price', 0), currency, unit=False)})"
                         for m in matched[:2])
        return f"From buy {text}" + (f" and {len(matched) - 2} more" if len(matched) > 2 else "")

    @staticmethod
    def _table(c: _Canvas, y: float, rows: list, limit: int, notes: Optional[list] = None) -> float:
        """Three-column rows of (text, color); returns the y below the last one."""
        for i, row in enumerate(rows[:limit]):
            c.rule(y)
            for x, anchor, (value, color) in zip((PAD, PAD + 70, WIDTH - PAD), ("start", "start", "end"), row):
                c.text(x, y + 26, value, 16, color, 500, anchor)
            y += 40
            if notes and notes[i]:
                c.text(PAD + 70, y + 4, notes[i], 13, MUTED, 400)
                y += 16
        if len(rows) > limit:
            c.rule(y)
            c.text(PAD, y + 24, f"{len(rows) - limit} more not shown", 14, MUTED, 400)
            y += 36
        return y

    def rankings_card(self, title: str, ranked: list, is_tickers: bool = False) -> io.BytesIO:
        c = _Canvas()
        self._header(c, title, "Ranked by realised profit")
        y, row = 94, 58
        c.rect(PAD, y, INNER, len(ranked) * row + 8, PANEL, 16)
        for i, item in enumerate(ranked):
            mid, pnl, cur = y + 4 + i * row + row / 2, item.get("realisedPnl", 0), item.get("currency") or "KHR"
            if i:
                c.rule(mid - row / 2, PAD + 18, WIDTH - PAD - 18)
            c.text(PAD + 18, mid + 6, i + 1, 18, MUTED, 600)
            c.text(PAD + 50, mid + 6, _symbol(item.get("ticker")), 19, INK, 600)
            if not is_tickers:
                bought_at = f" at {_money(item['buyPrice'], cur, unit=False)}" if item.get("buyPrice") else ""
                c.text(PAD + 150, mid + 6, f"Buy #{item.get('seq', '?')}{bought_at}", 15, MUTED, 400)
            c.text(WIDTH - PAD - 18, mid + 6, _money(pnl, cur, sign=True), 18, _tone(pnl), 600, "end")
        y += len(ranked) * row + 8
        c.footer(y + 32)
        return c.png(y + 52)


def _heat(pct: float) -> str:
    """Muted to vivid as the move approaches 2.5%."""
    if not pct:
        return "#2d374a"
    dull, vivid = ((29, 58, 56), (8, 150, 98)) if pct > 0 else ((68, 40, 54), (205, 44, 70))
    k = min(abs(pct) / 2.5, 1)
    return "#%02x%02x%02x" % tuple(round(a + (b - a) * k) for a, b in zip(dull, vivid))


def _treemap(cells: list, x: float, y: float, w: float, h: float) -> list:
    """Squarified treemap of (item, weight) -> (item, x, y, w, h)."""
    total = sum(weight for _, weight in cells)
    queue = sorted(((item, weight * w * h / total) for item, weight in cells), key=lambda t: -t[1])

    def worst(areas, side):
        s = sum(areas)
        return max(max(side * side * a / (s * s), s * s / (side * side * a)) for a in areas)

    placed = []
    while queue:
        side, group = min(w, h), [queue.pop(0)]
        while queue:
            areas = [a for _, a in group]
            if worst(areas + [queue[0][1]], side) > worst(areas, side):
                break
            group.append(queue.pop(0))
        depth, offset = sum(a for _, a in group) / side, 0.0
        for item, area in group:
            length = area / depth
            placed.append((item, x, y + offset, depth, length) if w >= h else (item, x + offset, y, length, depth))
            offset += length
        if w >= h:
            x, w = x + depth, w - depth
        else:
            y, h = y + depth, h - depth
    return placed
