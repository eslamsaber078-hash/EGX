from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import NewsItem, Stock
from app.services.config_store import get_setting, set_setting
from app.services.news_feed import content_hash, fetch_universe_news

logger = logging.getLogger(__name__)

SUPPORTED_NEWS_PROVIDERS = {"google_news"}

SENTIMENT_VALUE = {
    ("positive", "high"): 90,
    ("positive", "medium"): 76,
    ("positive", "low"): 60,
    ("neutral", "high"): 50,
    ("neutral", "medium"): 50,
    ("neutral", "low"): 50,
    ("negative", "low"): 40,
    ("negative", "medium"): 24,
    ("negative", "high"): 10,
}


class NewsLLMUnavailable(RuntimeError):
    pass


class LLMNewsAnalyzer:
    """OpenAI-compatible chat completion client for news classification.

    Configure LLM_BASE_URL / LLM_API_KEY / LLM_MODEL to enable.  Without a
    configured provider the platform keeps running and reports news analysis
    as unavailable (no fake news is generated).
    """

    def __init__(self) -> None:
        s = get_settings()
        self.base_url = (s.llm_base_url or "").rstrip("/")
        self.api_key = s.llm_api_key
        self.model = s.llm_model

    @property
    def available(self) -> bool:
        return bool(self.base_url and self.api_key and self.model)

    def classify(self, title: str, body: str, symbols: list[str]) -> dict:
        if not self.available:
            raise NewsLLMUnavailable("No LLM provider configured")
        prompt = (
            "You are a financial news classifier for the Egyptian Exchange. "
            f"Allowed symbols: {', '.join(symbols)}. "
            "Return strict JSON with keys: symbols (list), sentiment "
            "(positive|negative|neutral), impact (low|medium|high), summary (one sentence in Arabic). "
            "Do not invent facts."
        )
        resp = httpx.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": f"{title}\n\n{body[:4000]}"},
                ],
                "response_format": {"type": "json_object"},
                "temperature": 0.1,
            },
            timeout=30,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return json.loads(content)


def news_availability(db: Session | None = None) -> dict:
    s = get_settings()
    llm = LLMNewsAnalyzer()
    provider = (s.news_provider or "none").lower()
    base = {
        "provider": provider,
        "llm_configured": llm.available,
        "classifier": "keywords",
    }
    if provider in ("", "none"):
        return {
            **base,
            "available": False,
            "reason_ar": "لا يوجد مزوّد أخبار مُهيأ. يعمل باقي النظام بشكل طبيعي بدون تحليل الأخبار.",
        }
    if provider not in SUPPORTED_NEWS_PROVIDERS:
        return {
            **base,
            "available": False,
            "reason_ar": "مزوّد الأخبار المحدد غير مدعوم. المزوّد المدعوم حاليًا: google_news.",
        }
    if s.demo_mode:
        return {
            **base,
            "available": False,
            "reason_ar": "وضع البيانات التجريبية لا يجلب أخبارًا حقيقية. يعمل التحليل بدون مكوّن الأخبار.",
        }

    report = (get_setting(db, "news_sync", {}) or {}) if db is not None else {}
    stored = 0
    if db is not None:
        stored = int(
            db.scalar(select(func.count(NewsItem.id)).where(NewsItem.is_demo.is_(False))) or 0
        )

    if report.get("ok") or stored:
        stale_note = None
        if report and not report.get("ok"):
            stale_note = "آخر مزامنة للأخبار تعذّرت؛ تُعرض العناوين المخزّنة سابقًا خلال آخر 30 يومًا."
        return {
            **base,
            "available": True,
            "last_at": report.get("at"),
            "stored_total": stored,
            "stocks_covered": report.get("stocks_covered"),
            "total_stocks": report.get("total_stocks"),
            "reason_ar": stale_note,
            "note_ar": stale_note
            or "عناوين حقيقية من Google News مع ذكر المصدر وتاريخ النشر. التصنيف إيجابي/سلبي آلي بالكلمات المفتاحية وليس تحليلًا بشريًا.",
        }
    if report and not report.get("ok"):
        return {
            **base,
            "available": False,
            "last_at": report.get("at"),
            "reason_ar": "تعذّر جلب الأخبار من المزوّد في آخر مزامنة؛ تستمر الإشارات بدون مكوّن الأخبار.",
        }
    return {
        **base,
        "available": False,
        "reason_ar": "لم تتم مزامنة الأخبار بعد. ستُجلب العناوين مع أول تحديث للبيانات.",
    }


def sync_news(
    db: Session,
    stocks: list[Stock] | None = None,
    *,
    force: bool = False,
    fetcher=fetch_universe_news,
) -> dict:
    """Fetch real headlines from the configured provider and store new items.

    Failures are contained: the market sync and signal engine keep working
    without the news component, and the UI reports the provider as unavailable.
    """
    s = get_settings()
    provider = (s.news_provider or "none").lower()
    if provider in ("", "none") or s.demo_mode or provider not in SUPPORTED_NEWS_PROVIDERS:
        return {"available": False, "skipped": True, "provider": provider}

    stocks = stocks or db.scalars(select(Stock).where(Stock.is_active.is_(True))).all()
    if not stocks:
        return {"available": True, "skipped": True, "provider": provider, "stored": 0}

    last = get_setting(db, "news_sync", {}) or {}
    if not force and last.get("at"):
        try:
            age_h = (
                datetime.now(timezone.utc) - datetime.fromisoformat(last["at"])
            ).total_seconds() / 3600
        except (TypeError, ValueError):
            age_h = float("inf")
        if last.get("ok") and age_h < float(s.news_sync_hours):
            return {
                "available": True,
                "skipped": True,
                "provider": provider,
                "last_at": last["at"],
                "stored": last.get("stored", 0),
            }
        if not last.get("ok") and age_h < 0.17:
            # Recent failure: do not hammer the public feed on every manual refresh.
            return {
                "available": True,
                "skipped": True,
                "provider": provider,
                "last_at": last.get("at"),
                "stored": last.get("stored", 0),
            }

    try:
        results = fetcher(
            stocks,
            lookback_days=s.news_lookback_days,
            limit_per_stock=s.news_max_per_stock,
        )
    except Exception as exc:
        logger.warning("News fetch failed: %s", exc)
        report = {
            "available": True,
            "ok": False,
            "at": datetime.now(timezone.utc).isoformat(),
            "provider": provider,
            "fetched": 0,
            "stored": 0,
            "duplicates": 0,
            "stocks_covered": 0,
            "total_stocks": len(stocks),
            "errors": [str(exc)[:200]],
        }
        set_setting(db, "news_sync", report)
        return report

    stored = 0
    duplicates = 0
    covered = 0
    for stock in stocks:
        items = results.get(stock.symbol) or []
        if items:
            covered += 1
        for item in items:
            digest = content_hash(stock.symbol, item["title"])
            exists = db.scalar(select(NewsItem.id).where(NewsItem.content_hash == digest).limit(1))
            if exists is not None:
                duplicates += 1
                continue
            db.add(
                NewsItem(
                    stock_id=stock.id,
                    title=item["title"][:300],
                    summary=(item.get("summary") or "")[:2000],
                    url=item["url"][:500],
                    source=(item.get("source") or "Google News")[:100],
                    published_at=item["published_at"],
                    sentiment=item.get("sentiment", "neutral"),
                    impact=item.get("impact", "low"),
                    content_hash=digest,
                    is_demo=False,
                )
            )
            stored += 1
    db.commit()

    report = {
        "available": True,
        "ok": True,
        "at": datetime.now(timezone.utc).isoformat(),
        "provider": provider,
        "fetched": sum(len(v) for v in results.values()),
        "stored": stored,
        "duplicates": duplicates,
        "stocks_covered": covered,
        "total_stocks": len(stocks),
        "errors": [],
    }
    set_setting(db, "news_sync", report)
    return report


def score_news(db: Session, stock_id: int, days: int = 30) -> tuple[float | None, list[dict], str | None]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    items = db.scalars(
        select(NewsItem).where(
            NewsItem.stock_id == stock_id,
            NewsItem.published_at >= cutoff,
            NewsItem.is_demo.is_(False),
        )
    ).all()
    if not items:
        return None, [], "لا توجد أخبار متاحة لهذا السهم خلال آخر 30 يومًا."

    weighted: list[tuple[float, float]] = []
    briefs: list[dict] = []
    for item in items:
        base = SENTIMENT_VALUE.get((item.sentiment, item.impact), 50)
        recency = max(0.3, 1 - (datetime.now(timezone.utc) - _aware(item.published_at)).days / days)
        weight = recency * {"high": 1.5, "medium": 1.0, "low": 0.6}.get(item.impact, 0.6)
        weighted.append((base, weight))
        briefs.append(
            {
                "title": item.title,
                "sentiment": item.sentiment,
                "impact": item.impact,
                "source": item.source,
                "url": item.url,
                "published_at": item.published_at.isoformat(),
            }
        )
    total_w = sum(w for _, w in weighted)
    score = sum(v * w for v, w in weighted) / total_w if total_w else None
    return (round(score, 1) if score is not None else None), briefs, None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
