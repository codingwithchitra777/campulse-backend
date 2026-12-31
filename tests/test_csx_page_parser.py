import json

import pytest

from app.services.csx_page_parser import parse_market_page


def make_page(stocks, stale=False, split=None):
    """Mimic the page: escaped JSON strings pushed in arbitrary-sized chunks."""
    payload = '5:["$","$L1",null,' + json.dumps({
        "index": {"fetchedAt": "2000-01-01T00:00:00Z", "stale": not stale},
        "stocks": stocks,
        "quotesDate": "2026-12-31",
        "fetchedAt": "2026-12-31T05:42:19Z",
        "stale": stale,
        "history": [{"date": "2026-12-30", "close": 547.93}],
    }, separators=(",", ":"), ensure_ascii=False) + "]\n"
    split = split or len(payload)
    chunks = [payload[i:i + split] for i in range(0, len(payload), split)]
    return "<html>" + "".join(
        f"<script>self.__next_f.push([1,{json.dumps(c, ensure_ascii=False)}])</script>" for c in chunks
    ) + "</html>"


STOCKS = [
    {"symbol": "ABC", "name": 'ធនាគារ "អេស៊ីលីដា" [x]', "price": 9780, "change": 60},
    {"symbol": "GTI", "name": "Grand Twins", "price": 7980, "change": -20},
    {"symbol": "DBDE", "name": "DBD", "price": 2130, "change": 0},
]


@pytest.mark.parametrize("split", [None, 37])
def test_parses_prices_direction_and_freshness(split):
    page = parse_market_page(make_page(STOCKS, split=split))
    assert page.prices == [
        {"ticker": "ABC", "price": 9780.0, "change": 60, "change_direction": "up"},
        {"ticker": "GTI", "price": 7980.0, "change": -20, "change_direction": "down"},
        {"ticker": "DBDE", "price": 2130.0, "change": 0, "change_direction": "equal"},
    ]
    assert page.fetched_at == "2026-12-31T05:42:19Z"
    assert page.stale is False


def test_reports_stale_source():
    assert parse_market_page(make_page(STOCKS, stale=True)).stale is True


def test_skips_rows_without_a_usable_price():
    bad = [{"symbol": "PAS", "price": None}, {"symbol": "PPAP", "price": 0}, {"price": 5}]
    assert [p["ticker"] for p in parse_market_page(make_page(STOCKS + bad)).prices] == ["ABC", "GTI", "DBDE"]


@pytest.mark.parametrize("page", ["", "<html>Just a moment...</html>", make_page([])])
def test_unexpected_page_raises(page):
    with pytest.raises(ValueError):
        parse_market_page(page)
