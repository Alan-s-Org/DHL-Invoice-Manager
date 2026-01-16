"""Exchange rate fetching for USD/EUR conversion."""
import httpx
from datetime import datetime, timedelta
from typing import Optional
import os

# Cache for exchange rate
_rate_cache = {
    "rate": None,
    "fetched_at": None,
    "cache_duration": timedelta(hours=6)  # Refresh every 6 hours
}


async def get_usd_eur_rate() -> float:
    """
    Get current USD to EUR exchange rate.
    Uses frankfurter.app API (free, no API key required).
    Falls back to a default rate if API fails.

    Returns:
        Exchange rate (1 USD = X EUR)
    """
    # Check cache
    if (_rate_cache["rate"] is not None and
        _rate_cache["fetched_at"] is not None and
        datetime.now() - _rate_cache["fetched_at"] < _rate_cache["cache_duration"]):
        return _rate_cache["rate"]

    # Try to fetch fresh rate
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            # Try frankfurter.app first (free, reliable)
            response = await client.get("https://api.frankfurter.app/latest?from=USD&to=EUR")
            if response.status_code == 200:
                data = response.json()
                rate = data["rates"]["EUR"]
                _rate_cache["rate"] = rate
                _rate_cache["fetched_at"] = datetime.now()
                print(f"Fetched USD/EUR rate: {rate}")
                return rate
    except Exception as e:
        print(f"Error fetching exchange rate from frankfurter: {e}")

    # Try backup API (exchangerate-api)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get("https://open.er-api.com/v6/latest/USD")
            if response.status_code == 200:
                data = response.json()
                rate = data["rates"]["EUR"]
                _rate_cache["rate"] = rate
                _rate_cache["fetched_at"] = datetime.now()
                print(f"Fetched USD/EUR rate from backup: {rate}")
                return rate
    except Exception as e:
        print(f"Error fetching exchange rate from backup: {e}")

    # Use cached rate if available, otherwise default
    if _rate_cache["rate"] is not None:
        print(f"Using cached rate: {_rate_cache['rate']}")
        return _rate_cache["rate"]

    # Default fallback rate (approximate)
    default_rate = 0.92
    print(f"Using default USD/EUR rate: {default_rate}")
    return default_rate


def get_cached_rate() -> Optional[float]:
    """Get the cached exchange rate synchronously (for non-async contexts)."""
    return _rate_cache["rate"]


def usd_to_eur(usd_amount: float, rate: float = None) -> float:
    """Convert USD amount to EUR."""
    if usd_amount is None:
        return None
    if rate is None:
        rate = _rate_cache["rate"] or 0.92
    return round(usd_amount * rate, 2)
