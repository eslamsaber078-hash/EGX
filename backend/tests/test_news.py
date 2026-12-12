import hashlib
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace

from app.models.entities import AppSetting, NewsItem, Stock
from app.services import news
from app.services.news_feed import (
    classify,
    content_hash,
    is_relevant,
    normalize_arabic,
    parse_feed,
)

NOW = datetime.now(timezone.utc)


def rss(items: list[tuple[str, str, datetime, str]]) -> str:
    entries = "".join(
        f"<item><title>{title}</title><link>{link}</link>"
        f"<pubDate>{format_datetime(published)}</pubDate>"
        f"<source url=\"https://example.test\">{source}</source>"
        f"<description>&lt;a href=\"{link}\"&gt;{title}&lt;/a&gt;&amp;nbsp;&amp;nbsp;{source}</description></item>"
        for title, link, published, source in items
    )
    return f'<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>t</title>{entries}</channel></rss>'


def test_classify_positive_high_impact():
    sentiment, impact = classify("الدلتا للسكر تعلن أرباحًا قياسية وتوزيعات نقدية")
    assert (sentiment, impact) == ("positive", "high")


def test_classify_negative_high_impact():
    sentiment, impact = classify("تقرير يكشف أزمة سيولة وخسائر كبيرة في الشركة")
    assert (sentiment, impact) == ("negative", "high")


def test_classify_neutral_low_impact():
    sentiment, impact = classify("الشركة تعقد اجتماع الجمعية العامة العادية")
    assert (sentiment, impact) == ("neutral", "low")


def test_arabic_normalization_strips_prefixes():
    assert normalize_arabic("الأرباح") == "الارباح"
    assert is_relevant("شركة الدلتا للسكر تعلن نتائجها", ("الدلتا للسكر", "Delta Sugar"), "SUGR")


def test_relevance_rejects_generic_word_matches():
    assert not is_relevant(
        "مباراة فريقي مالية كفر الزيات والمصرية للاتصالات في بطولة",
        ("كونتاكت المالية القابضة", "Contact Financial Holding"),
        "CCAP",
    )
    assert is_relevant(
        "مجموعة طلعت مصطفى توقع شراكة استراتيجية",
        ("مجموعة طلعت مصطفى", "Talaat Moustafa Group"),
        "TMGH",
    )


def test_parse_feed_filters_strips_source_and_summary():
    xml = rss(
        [
            (
                "مجموعة طلعت مصطفى توقع شراكة - المصري اليوم",
                "https://example.test/a",
                NOW - timedelta(days=2),
                "المصري اليوم",
            ),
            (
                "خبر قديم عن مجموعة طلعت مصطفى - المصري اليوم",
                "https://example.test/b",
                NOW - timedelta(days=45),
                "المصري اليوم",
            ),
        ]
    )
    items = parse_feed(
        xml,
        lookback_days=30,
        limit=8,
        names=("مجموعة طلعت مصطفى", "Talaat Moustafa Group"),
        symbol="TMGH",
    )
    assert len(items) == 1
    assert items[0]["title"] == "مجموعة طلعت مصطفى توقع شراكة"
    assert items[0]["source"] == "المصري اليوم"
    assert items[0]["summary"] == ""
    assert items[0]["sentiment"] == "positive"


def test_parse_feed_drops_irrelevant_titles():
    xml = rss(
        [
            (
                "مباراة كرة قدم في الدوري - اليوم السابع",
                "https://example.test/c",
                NOW - timedelta(days=1),
                "اليوم السابع",
            )
        ]
    )
    items = parse_feed(
        xml,
        lookback_days=30,
        limit=8,
        names=("كونتاكت المالية القابضة", "Contact Financial Holding"),
        symbol="CCAP",
    )
    assert items == []


def test_content_hash_is_per_symbol_and_stable():
    digest = content_hash("SUGR", "الدلتا للسكر تعلن نتائجها")
    assert digest == hashlib.sha256(f"SUGR|{normalize_arabic('الدلتا للسكر تعلن نتائجها').strip()}".encode()).hexdigest()
    assert digest != content_hash("COMI", "الدلتا للسكر تعلن نتائجها")


def _fake_settings(**overrides):
    values = {
        "news_provider": "google_news",
        "demo_mode": False,
        "news_lookback_days": 30,
        "news_max_per_stock": 8,
        "news_sync_hours": 6.0,
        "llm_base_url": None,
        "llm_api_key": None,
        "llm_model": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _session():
    from app.database.session import SessionLocal, init_db

    init_db()
    return SessionLocal()


def _fake_fetcher(stocks, *, lookback_days=30, limit_per_stock=8):
    return {
        stocks[0].symbol: [
            {
                "title": "الشركة التجريبية تعلن أرباحًا قوية",
                "summary": "",
                "url": "https://example.test/news/1",
                "source": "مصدر اختبار",
                "published_at": NOW - timedelta(days=1),
                "sentiment": "positive",
                "impact": "high",
            }
        ]
    }


def test_fetch_universe_news_batches_large_universe(monkeypatch):
    from app.services import news_feed

    calls: list[str] = []

    def fake_get(url, params=None, **kwargs):
        calls.append(params["q"])
        return SimpleNamespace(status_code=200, text=rss([]), raise_for_status=lambda: None)

    monkeypatch.setattr(news_feed.httpx, "get", fake_get)
    stocks = [
        SimpleNamespace(symbol=f"T{i:02d}", name_ar=f"شركة التجارة العربية رقم {i}", name="Test Co")
        for i in range(80)
    ]
    result = news_feed.fetch_universe_news(stocks, batch_delay=0)
    assert len(calls) > 1
    assert set(result) == {s.symbol for s in stocks}
    assert all(query.endswith("when:30d") for query in calls)
    # Names stay unencoded so httpx encodes the q parameter exactly once.
    assert all('"' in query and "%22" not in query for query in calls)


def test_sync_news_stores_and_dedups(monkeypatch):
    monkeypatch.setattr(news, "get_settings", lambda: _fake_settings())
    db = _session()
    stock = Stock(symbol="TSTN", name="Test News", name_ar="الشركة التجريبية", sector="Test", sector_ar="اختبار")
    try:
        db.add(stock)
        db.commit()
        db.refresh(stock)
        first = news.sync_news(db, [stock], force=True, fetcher=_fake_fetcher)
        assert first["ok"] is True
        assert first["stored"] == 1
        assert first["stocks_covered"] == 1
        second = news.sync_news(db, [stock], force=True, fetcher=_fake_fetcher)
        assert second["stored"] == 0
        assert second["duplicates"] == 1
        row = db.query(NewsItem).filter(NewsItem.stock_id == stock.id).one()
        assert row.is_demo is False
        assert row.source == "مصدر اختبار"
    finally:
        db.query(NewsItem).filter(NewsItem.stock_id == stock.id).delete()
        db.query(AppSetting).filter(AppSetting.key == "news_sync").delete()
        db.query(Stock).filter(Stock.symbol == "TSTN").delete()
        db.commit()
        db.close()


def test_news_availability_none_provider(monkeypatch):
    monkeypatch.setattr(news, "get_settings", lambda: _fake_settings(news_provider="none"))
    state = news.news_availability(None)
    assert state["available"] is False
    assert state["provider"] == "none"


def test_news_availability_configured_without_sync(monkeypatch):
    monkeypatch.setattr(news, "get_settings", lambda: _fake_settings())
    db = _session()
    try:
        db.query(AppSetting).filter(AppSetting.key == "news_sync").delete()
        db.commit()
        state = news.news_availability(db)
        assert state["available"] is False
        assert "لم تتم مزامنة" in state["reason_ar"]
    finally:
        db.close()
