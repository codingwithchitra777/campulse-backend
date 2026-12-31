from __future__ import annotations
import time
import requests
import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Dict, Any, List
import pytz
from app.core.config import settings
from app.repositories.price_history import PriceHistoryRepository
from app.services.csx_page_parser import parse_market_page
from app.services.redis_service import RedisService

logger = logging.getLogger(__name__)

PHNOM_PENH_TZ = pytz.timezone("Asia/Phnom_Penh")
SNAPSHOT_INTERVAL_SECONDS = 30 * 60
# The source is a broker's public web page, not an API: poll it gently.
POLL_INTERVAL_SECONDS = 3 * 60
# How often a worker checks whether a poll is due (the Redis lock sets the real pace),
# so a restarted worker that misses the lock does not wait a whole interval.
LOCK_CHECK_SECONDS = 15

# Standard CSX Stock Ticker Fallbacks (Riel prices)
FALLBACK_PRICES = {
    "PWSA": {"price": 7200.0, "change": 100, "change_direction": "up"},
    "GTI": {"price": 2800.0, "change": 20, "change_direction": "down"},
    "PPAP": {"price": 14000.0, "change": 0, "change_direction": "equal"},
    "PPSP": {"price": 2200.0, "change": 10, "change_direction": "up"},
    "PAS": {"price": 12500.0, "change": -100, "change_direction": "down"},
    "ABC": {"price": 7300.0, "change": 50, "change_direction": "up"},
    "PEPC": {"price": 2500.0, "change": 0, "change_direction": "equal"},
    "DBDE": {"price": 2100.0, "change": 5, "change_direction": "up"},
    "MJQE": {"price": 2100.0, "change": -10, "change_direction": "down"},
    "CGSM": {"price": 2500.0, "change": 15, "change_direction": "up"},
}

@dataclass
class PriceResult:
    ticker: str
    price: Optional[float]
    change: Optional[int] = None  # Change amount in riel
    change_direction: Optional[str] = None  # "up", "down", or "equal"
    raw: Dict[str, Any] = None

class PricingService:
    """
    CSX prices for main and growth board stocks, read from the public market page of a
    CSX member broker (see csx_page_parser) and served to callers from Redis.
    """
    def __init__(self):
        self._last_snapshot_ts = 0.0
        # Start a background daemon thread to periodically refresh prices
        threading.Thread(target=self._background_refresh_loop, daemon=True).start()

    def _background_refresh_loop(self):
        """Periodically refreshes the CSX prices cache in a separate thread."""
        logger.info("CSX pricing background refresh loop started.")
        self._startup_sync()
        while True:
            try:
                # Attempt to acquire lock to prevent thundering herd across workers
                if RedisService().acquire_lock("csx:poll_lock", timeout=POLL_INTERVAL_SECONDS):
                    prices = self._fetch_all_prices()
                    # Persist real (never fallback or old) prices as daily snapshots,
                    # throttled — the upsert makes the day's last write the close.
                    if prices and self._read_today(prices) and time.time() - self._last_snapshot_ts >= SNAPSHOT_INTERVAL_SECONDS:
                        self.snapshot_prices(prices)
                        self._last_snapshot_ts = time.time()
            except Exception as e:
                logger.error(f"Error in CSX price pre-fetch: {e}")
            time.sleep(LOCK_CHECK_SECONDS)

    def _startup_sync(self):
        """Sync last 60 days from DB to Redis on startup."""
        try:
            repo = PriceHistoryRepository()
            redis_service = RedisService()
            history = repo.get_recent_history_all(days=60)
            for entry in history:
                redis_service.save_sparkline_price(
                    entry["ticker"], 
                    entry["date"], 
                    float(entry["price"])
                )
            logger.info("Startup sync of CSX sparkline data to Redis complete.")
        except Exception as e:
            logger.error(f"Error in CSX sparkline startup sync: {e}")

    def snapshot_prices(self, prices: List[dict]) -> None:
        """Upsert one price_history row per ticker for today's Phnom Penh
        trading date. DB errors are logged, never propagated to the loop."""
        now = datetime.now(PHNOM_PENH_TZ)
        if now.weekday() >= 5:  # Saturday or Sunday
            return
            
        snapshot_date = now.date()
        date_str = snapshot_date.strftime("%Y-%m-%d")
        repo = PriceHistoryRepository()
        redis_service = RedisService()
        
        for p in prices:
            ticker = p.get('ticker')
            if not ticker:
                continue
                
            price = p.get('price')
            if price is None:
                continue
                
            try:
                # 1) Save to Postgres
                repo.upsert_snapshot(ticker, snapshot_date, int(price))
                # 2) Save to Redis Hash for fast sparkline retrieval
                redis_service.save_sparkline_price(ticker, date_str, float(price))
            except Exception as e:
                logger.error(f"Error saving snapshot for {ticker}: {e}")

    @staticmethod
    def _read_today(prices: List[dict]) -> bool:
        """True when the source read CSX today (Phnom Penh), so a source that is stuck
        on an old day never gets recorded as today's price."""
        try:
            read_at = datetime.fromisoformat(prices[0]["updated_at"].replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            return False
        return read_at.astimezone(PHNOM_PENH_TZ).date() == datetime.now(PHNOM_PENH_TZ).date()

    def _fetch_all_prices(self) -> List[dict]:
        """Read the market page and cache it in Redis. On any failure
        returns [] and leaves the last good prices cached."""
        try:
            r = requests.get(settings.csx_price_page_url, timeout=15.0)
            r.raise_for_status()
            page = parse_market_page(r.content.decode("utf-8", errors="replace"))
        except (requests.exceptions.RequestException, ValueError) as e:
            logger.warning(f"Error fetching CSX prices: {e}")
            return []

        # `updated_at` is when the source last read CSX, not when we polled, so the
        # app never presents old prices as fresh.
        prices = [{**p, "updated_at": page.fetched_at} for p in page.prices]
        RedisService().save_latest_prices(prices)
        return prices

    def get_latest_price(self, symbol: str) -> PriceResult:
        symbol = symbol.upper()
        
        # Read strictly from Redis
        cached_prices = RedisService().get_latest_prices()
        for p in cached_prices:
            if p.get("ticker") == symbol:
                return PriceResult(
                    ticker=symbol,
                    price=p.get("price"),
                    change=p.get("change"),
                    change_direction=p.get("change_direction")
                )

        # Fallback
        if symbol in FALLBACK_PRICES:
            fb = FALLBACK_PRICES[symbol]
            return PriceResult(
                ticker=symbol,
                price=fb["price"],
                change=fb["change"],
                change_direction=fb["change_direction"],
                raw={"fallback": True}
            )

        return PriceResult(ticker=symbol, price=None, raw={"error": "Price not found"})

    def get_all_prices(self) -> list:
        """Get all stock prices from Redis (no external API calls on demand)."""
        cached_prices = RedisService().get_latest_prices()
        if cached_prices:
            return cached_prices

        # If Redis is empty, build response from fallbacks
        fb_list = []
        for ticker, fb in FALLBACK_PRICES.items():
            fb_list.append({
                "ticker": ticker,
                "price": fb["price"],
                "change": fb["change"],
                "change_direction": fb["change_direction"]
            })
        return fb_list

# Instantiate a single global instance for dependency injection (Singleton)
pricing_service_instance = PricingService()
