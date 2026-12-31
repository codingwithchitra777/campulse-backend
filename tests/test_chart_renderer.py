"""Pure rendering tests: no database, Redis or network."""
from decimal import Decimal

import pytest

from app.services.markets import format_qty
from app.utils import chart_renderer
from app.utils.chart_renderer import ChartRenderer, _money, _treemap


@pytest.fixture
def svg(monkeypatch):
    """Capture the text drawn on each card while still rasterising it."""
    drawn = []
    original = chart_renderer._Canvas.png

    def png(self, height):
        drawn.append("".join(self.parts))
        return original(self, height)
    monkeypatch.setattr(chart_renderer._Canvas, "png", png)
    return drawn


def is_png(buf):
    return buf.getvalue().startswith(b"\x89PNG") and len(buf.getvalue()) > 5000


STOCKS = [
    {"ticker": "ABC", "price": 9780.0, "change": 60, "volume": 54439, "updated_at": "2026-12-31T05:42:19Z"},
    {"ticker": "PEPC", "price": 2050.0, "change": -50, "volume": 1934, "updated_at": "2026-12-31T05:42:19Z"},
    {"ticker": "JSL", "price": 2000.0, "change": 0, "volume": 0, "updated_at": "2026-12-31T05:42:19Z"},
]


def test_money_uses_each_currency():
    assert _money(Decimal("9780.0000")) == "9,780 riel"
    assert _money(-40.5, "USD", sign=True) == "-$40.50"
    assert _money(1200, "KHR", sign=True, unit=False) == "+1,200"


def test_quantities_drop_database_padding():
    assert [format_qty(v) for v in (Decimal("90.0000"), Decimal("1.5000"), 12000, 0)] == ["90", "1.5", "12,000", "0"]


def test_price_card_shows_only_known_facts(svg):
    assert is_png(ChartRenderer().price_card("ABC", 9780, 60, [9700, 9720, 9780], 54439, "2026-12-31T05:42:19Z"))
    assert "31 Dec 2026, 12:42" in svg[0] and "Shares traded" in svg[0]
    assert is_png(ChartRenderer().price_card("ABC", 9780, 60))
    for unknown in ("Shares traded", "Recent high", "2026", "Line:"):
        assert unknown not in svg[1]


def test_market_cards(svg):
    assert is_png(ChartRenderer().all_stocks_card(STOCKS, {"ABC": [1, 2, 3]}))
    assert is_png(ChartRenderer().heatmap_card(STOCKS))
    assert all(s["ticker"] in svg[1] for s in STOCKS)
    # Older cached prices have no volume or timestamp.
    assert is_png(ChartRenderer().heatmap_card([{"ticker": "ABC", "price": 9780.0, "change": 60}]))


def test_treemap_fills_the_area_without_overlap():
    placed = _treemap([(i, w) for i, w in enumerate([50, 20, 10, 5, 5, 1])], 0, 0, 100, 80)
    assert sum(w * h for *_, w, h in placed) == pytest.approx(8000)
    for i, (_, x, y, w, h) in enumerate(placed):
        assert x >= 0 and y >= 0 and x + w <= 100.001 and y + h <= 80.001
        for _, x2, y2, w2, h2 in placed[i + 1:]:
            assert x + w <= x2 + .001 or x2 + w2 <= x + .001 or y + h <= y2 + .001 or y2 + h2 <= y + .001


def test_portfolio_keeps_currencies_apart(svg):
    rows = [
        {"ticker": "ABC", "currency": "KHR", "remainingQty": 10, "lastPrice": Decimal(9780), "avgCostRemaining": Decimal(9000),
         "realisedPnl": Decimal(0), "unrealisedPnl": Decimal(7800), "unrealisedPnlPercent": 8.67},
        {"ticker": "AAPL", "currency": "USD", "remainingQty": 2, "lastPrice": None, "avgCostRemaining": None,
         "realisedPnl": Decimal("-3.25"), "unrealisedPnl": Decimal(0), "unrealisedPnlPercent": 0},
    ]
    assert is_png(ChartRenderer().portfolio_card("u", rows))
    assert "+7,800 riel" in svg[0] and "-$3.25" in svg[0] and "No price" in svg[0]


def test_user_text_is_escaped():
    assert is_png(ChartRenderer().trade_card("<A&B>", "BUY", 100, 5, 1, 1))
    assert is_png(ChartRenderer().position_card("ZZZ", {}))
    assert is_png(ChartRenderer().stock_detail_card("ZZZ", [], [], [], {}))
    assert is_png(ChartRenderer().rankings_card("Top stocks", [{"ticker": "ABC", "realisedPnl": Decimal(5)}], True))
