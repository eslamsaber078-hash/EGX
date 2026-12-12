from __future__ import annotations

from app.core.config import get_settings
from app.data_providers.base import MarketDataProvider, ProviderError
from app.data_providers.demo import DemoMarketDataProvider
from app.data_providers.yahoo import YahooProvider


class YounitProvider:
    """Placeholder adapter for EFG Hermes Younit.

    Younit is a real platform (launched Nov 2026) but it requires an account,
    an API key and access to its official API documentation.  We do not invent
    endpoints.  Set YOUNIT_API_KEY / YOUNIT_BASE_URL and implement the two
    methods below using the official docs to go live.
    """

    name = "younit"
    is_demo = False

    def __init__(self, api_key: str | None, base_url: str | None) -> None:
        self.api_key = api_key
        self.base_url = base_url

    def _require_config(self) -> None:
        if not self.api_key or not self.base_url:
            raise ProviderError(
                "Younit غير مُهيأ: يجب ضبط YOUNIT_API_KEY و YOUNIT_BASE_URL "
                "وفق توثيق API الرسمي قبل استخدام المزوّد الحقيقي."
            )

    def list_stocks(self):
        self._require_config()
        raise ProviderError("Younit adapter not implemented yet — see provider documentation.")

    def get_daily_ohlcv(self, symbol, start=None):
        self._require_config()
        raise ProviderError("Younit adapter not implemented yet — see provider documentation.")

    def list_indices(self):
        self._require_config()
        raise ProviderError("Younit adapter not implemented yet — see provider documentation.")

    def get_index_history(self, symbol):
        self._require_config()
        raise ProviderError("Younit adapter not implemented yet — see provider documentation.")


_provider: MarketDataProvider | None = None


def get_provider() -> MarketDataProvider:
    global _provider
    if _provider is not None:
        return _provider
    settings = get_settings()
    if settings.market_data_provider == "younit":
        _provider = YounitProvider(settings.younit_api_key, settings.younit_base_url)
    elif settings.market_data_provider == "yahoo":
        _provider = YahooProvider()
    else:
        _provider = DemoMarketDataProvider()
    return _provider


def reset_provider() -> None:
    global _provider
    _provider = None
