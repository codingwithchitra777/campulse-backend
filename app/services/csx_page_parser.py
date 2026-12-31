"""Parses CSX stock prices out of the public market page of a CSX member broker
(Cambodia Securities Plc). CSX's own JSON endpoint went away in December 2026.

The page is a Next.js app: its data ships as escaped JSON strings inside
`self.__next_f.push([1,"..."])` script tags. We join those strings and decode the
`stocks` array. This is a web page, not an API contract, so anything unexpected
raises ValueError and the caller keeps the last good prices.
"""
from __future__ import annotations
import json
import re
from dataclasses import dataclass
from typing import List, Optional

_CHUNK = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', re.S)


@dataclass
class ParsedPage:
    prices: List[dict]
    fetched_at: Optional[str]  # ISO UTC time the broker last read CSX


def parse_market_page(page: str) -> ParsedPage:
    payload = "".join(json.loads(m) for m in _CHUNK.findall(page))
    marker = '"stocks":'
    start = payload.find(marker + "[")
    if start < 0:
        raise ValueError("stocks array not found in market page")
    stocks, end = json.JSONDecoder().raw_decode(payload, start + len(marker))

    prices = []
    for stock in stocks:
        try:
            ticker = str(stock["symbol"]).strip().upper()
            price = float(stock["price"])
            change = int(float(stock.get("change") or 0))
            volume = int(stock.get("amount") or 0)
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if not ticker or not price > 0:
            continue
        prices.append({
            "ticker": ticker,
            "price": price,
            "change": change,
            "change_direction": "up" if change > 0 else "down" if change < 0 else "equal",
            "volume": volume,  # shares traded today
        })
    if not prices:
        raise ValueError("no usable stock prices in market page")

    # `fetchedAt` follows the array as its sibling, before the index history. The page's
    # own `stale` flag is ignored: it is set even on prices read a couple of minutes ago.
    tail = payload[end:].split('"history"', 1)[0][:1000]
    fetched = re.search(r'"fetchedAt":"([^"]+)"', tail)
    return ParsedPage(prices=prices, fetched_at=fetched.group(1) if fetched else None)
