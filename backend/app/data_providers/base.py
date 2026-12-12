"""Data provider abstraction.

The rest of the application only depends on this interface.  A real provider
(e.g. EFG Hermes Younit) can be added by implementing ``MarketDataProvider``
and registering it in ``registry.py``.  We intentionally do NOT invent any
external endpoint: the Younit adapter raises a clear configuration error until
valid credentials and the official endpoint documentation are supplied.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Protocol

import pandas as pd


class ProviderError(Exception):
    """Raised when a market data provider cannot fulfil a request."""


@dataclass(frozen=True)
class StockMeta:
    symbol: str
    name: str
    name_ar: str
    sector: str
    sector_ar: str


@dataclass(frozen=True)
class IndexMeta:
    symbol: str
    name_ar: str


class MarketDataProvider(Protocol):
    name: str
    is_demo: bool

    def list_stocks(self) -> list[StockMeta]: ...

    def get_daily_ohlcv(self, symbol: str, start: date | None = None) -> pd.DataFrame:
        """Return DataFrame [date, open, high, low, close, volume] sorted by date."""
        ...

    def list_indices(self) -> list[IndexMeta]: ...

    def get_index_history(self, symbol: str) -> pd.DataFrame:
        """Return DataFrame [date, close] sorted by date."""
        ...
