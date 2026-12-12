"""Google News RSS news feed with transparent keyword-based classification.

This provider aggregates real headlines from Google News (public RSS, no key),
keeps the publisher and publication time for every item, and labels sentiment
using a documented Arabic/English keyword lexicon.  It is *not* an AI analyst
and the UI says so.  No headline is ever fabricated: an empty feed simply
produces no news rows for that stock.
"""
from __future__ import annotations

import hashlib
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

GOOGLE_NEWS_ENDPOINT = "https://news.google.com/rss/search"
_USER_AGENT = "Mozilla/5.0 (compatible; EGXIntelligence/1.0)"

_DIACRITICS = re.compile(r"[\u064B-\u065F\u0670]")
_TAG_RE = re.compile(r"<[^>]+>")
_WORD_RE = re.compile(r"[0-9a-zA-Z\u0600-\u06FF]+")

# Keywords are stored after the same normalisation applied to headlines.
_POSITIVE_AR = [
    "ارباح", "ربح", "نمو", "ارتفاع", "صعود", "مكاسب", "تحسن", "توزيعات", "توزيع",
    "زياده", "قفزه", "تعاقد", "عقود", "شراكه", "استحواذ", "اندماج", "توسع",
    "نجاح", "فوز", "ايجابي", "انتعاش", "طفره", "رفع", "تدفق", "قوي",
]
_POSITIVE_EN = [
    "profit", "profits", "growth", "rise", "rises", "surge", "gain", "gains",
    "record", "dividend", "dividends", "expand", "expansion", "contract",
    "contracts", "partnership", "acquisition", "upbeat", "strong", "beat",
    "beats", "upgrade", "rally",
]
_NEGATIVE_AR = [
    "خساير", "خساره", "تراجع", "هبوط", "انخفاض", "ازمه", "غرامه", "تحقيق",
    "مخالفه", "مخالفات", "ديون", "تعثر", "ايقاف", "تسريح", "ضغوط", "تباطو",
    "دعوي", "قضيه", "انهيار", "افلاس", "تخفيض", "تحذير", "سلبي", "توقف",
]
_NEGATIVE_EN = [
    "loss", "losses", "fall", "falls", "drop", "drops", "decline", "declines",
    "slump", "crisis", "fine", "penalty", "probe", "lawsuit", "debt", "default",
    "halt", "layoffs", "warning", "downgrade", "weak", "miss", "misses",
]
_HIGH_IMPACT_AR = [
    "نتايج", "ارباح", "خساير", "توزيعات", "استحواذ", "اندماج", "غرامه",
    "تحقيق", "عقود", "صفقه", "ايقاف", "تعثر", "افلاس", "طرح", "اكتتاب",
    "زياده راس المال", "تخفيض راس المال",
]
_HIGH_IMPACT_EN = [
    "earnings", "results", "acquisition", "merger", "penalty", "probe",
    "lawsuit", "default", "bankruptcy", "ipo", "dividend", "guidance",
]
_MEDIUM_IMPACT_AR = [
    "نمو", "تراجع", "ارتفاع", "انخفاض", "تعاقد", "شراكه", "توسع", "توقعات",
    "تشغيل", "انتاج",
]
_MEDIUM_IMPACT_EN = [
    "growth", "decline", "contract", "partnership", "expansion", "outlook",
    "production", "forecast",
]

# Words too generic to prove that a headline is really about the company.
_GENERIC_EN = {
    "company", "group", "egypt", "egyptian", "holding", "bank", "financial",
    "investment", "capital", "industries", "industrial", "development",
    "national", "middle", "east",
}
_GENERIC_AR = {
    "مدينه", "ماليه", "استثمارات", "قابضه", "تنميه", "اسكان", "دولي",
    "تجاري", "صناعات", "صناعه", "مجموعه", "شركه", "بنك", "مصر",
    "انشاء", "مستشفي", "اسمده", "اسمنت", "زيوت", "غذائيه", "اتصالات",
    "بتروكيماويات", "تعمير", "قناه", "سويس",
}
_COMMON_EN_WORDS = {"east", "west", "north", "south", "gold", "oil", "bank"}


def normalize_arabic(text: str) -> str:
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    text = _DIACRITICS.sub("", text)
    return text


def _strip_arabic_prefix(word: str) -> str:
    for prefix in ("وال", "بال", "كال", "فال", "لل", "ال"):
        if word.startswith(prefix) and len(word) - len(prefix) >= 3:
            return word[len(prefix):]
    return word


def _words(text: str) -> list[str]:
    return _WORD_RE.findall(text)


def _keyword_hits(text_ar: str, words_en: set[str], keywords_ar: list[str], keywords_en: list[str]) -> int:
    hits = sum(1 for k in keywords_ar if k in text_ar)
    hits += sum(1 for k in keywords_en if k in words_en)
    return hits


def classify(title: str, summary: str = "") -> tuple[str, str]:
    """Return (sentiment, impact) using the documented keyword lexicon."""
    text = normalize_arabic(f"{title} {summary}".lower())
    words_en = set(_words(text))
    pos = _keyword_hits(text, words_en, _POSITIVE_AR, _POSITIVE_EN)
    neg = _keyword_hits(text, words_en, _NEGATIVE_AR, _NEGATIVE_EN)
    if pos > neg:
        sentiment = "positive"
    elif neg > pos:
        sentiment = "negative"
    else:
        sentiment = "neutral"

    title_text = normalize_arabic(title.lower())
    title_words = set(_words(title_text))
    if _keyword_hits(title_text, title_words, _HIGH_IMPACT_AR, _HIGH_IMPACT_EN):
        impact = "high"
    elif _keyword_hits(title_text, title_words, _MEDIUM_IMPACT_AR, _MEDIUM_IMPACT_EN):
        impact = "medium"
    else:
        impact = "low"
    return sentiment, impact


def company_tokens(name_ar: str, name: str) -> set[str]:
    tokens: set[str] = set()
    for word in _words(normalize_arabic(name_ar.lower())):
        word = _strip_arabic_prefix(word)
        if len(word) >= 4 and word not in _GENERIC_AR:
            tokens.add(word)
    for word in _words(name.lower()):
        if len(word) >= 4 and word not in _GENERIC_EN:
            tokens.add(word)
    return tokens


def is_relevant(title: str, names: tuple[str, str], symbol: str) -> bool:
    text = normalize_arabic(title.lower())
    for name in names:
        if normalize_arabic(name.lower()) in text:
            return True
    words = set(_words(text))
    ticker = symbol.lower()
    if ticker not in _COMMON_EN_WORDS and ticker in words:
        return True
    return bool(company_tokens(names[0], names[1]) & words)


def _clean_summary(raw: str, title: str, source: str) -> str:
    text = _TAG_RE.sub(" ", raw or "")
    text = re.sub(r"&nbsp;|\s+", " ", text).strip()
    if text.startswith(title):
        rest = text[len(title):].strip(" -–|·")
        if source:
            rest = rest.removeprefix(source).strip(" -–|·")
        if not rest or rest == source:
            return ""
        return rest[:280]
    if normalize_arabic(text.lower()) == normalize_arabic(title.lower()):
        return ""
    return text[:280]


def parse_feed(
    xml_text: str,
    *,
    lookback_days: int,
    limit: int,
    names: tuple[str, str] | None = None,
    symbol: str = "",
) -> list[dict]:
    """Parse a Google News RSS document into clean headline dicts."""
    root = ET.fromstring(xml_text)
    cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    items: list[dict] = []
    for node in root.findall(".//item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        if not title or not link:
            continue
        source_node = node.find("source")
        source = (source_node.text or "").strip() if source_node is not None else "Google News"
        suffix = f" - {source}"
        if source and title.endswith(suffix):
            title = title[: -len(suffix)].strip()
        published = _parse_date(node.findtext("pubDate"))
        if published is None or published < cutoff:
            continue
        if names and not is_relevant(title, names, symbol):
            continue
        sentiment, impact = classify(title)
        items.append(
            {
                "title": title,
                "summary": _clean_summary(
                    node.findtext("description") or "", title, source or ""
                ),
                "url": link,
                "source": source or "Google News",
                "published_at": published,
                "sentiment": sentiment,
                "impact": impact,
            }
        )
    items.sort(key=lambda i: i["published_at"], reverse=True)
    return items[:limit]


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def content_hash(symbol: str, title: str) -> str:
    key = f"{symbol}|{normalize_arabic(title.lower()).strip()}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _query_batches(names: list[str], max_query_bytes: int) -> list[list[str]]:
    """Split company names into URL-sized OR groups for Google News.

    Pieces stay unencoded because httpx percent-encodes the ``q`` parameter
    once; quoting them here would double-encode the quotes and break search.
    """
    batches: list[list[str]] = []
    current: list[str] = []
    size = 0
    for name in names:
        piece = f'"{name}"'
        encoded_len = len(quote(piece))
        add = encoded_len + (4 if current else 0)  # " OR "
        if current and size + add > max_query_bytes:
            batches.append(current)
            current = []
            size = 0
            add = encoded_len
        current.append(piece)
        size += add
    if current:
        batches.append(current)
    return batches


def fetch_universe_news(
    stocks,
    *,
    lookback_days: int = 30,
    limit_per_stock: int = 8,
    timeout: float = 30.0,
    max_query_bytes: int = 2800,
    batch_delay: float = 1.5,
) -> dict[str, list[dict]]:
    """Fetch Google News in a few OR-grouped queries and map headlines per stock.

    The public feed rate-limits rapid per-stock requests, so names are grouped
    into a handful of queries sized to stay under common URL limits.  Only
    headlines whose title mentions the company name, its ticker, or a
    distinctive name token are kept.
    """
    names = [s.name_ar for s in stocks if getattr(s, "name_ar", "")]
    if not names:
        return {}

    items: list[dict] = []
    seen: set[str] = set()
    batches = _query_batches(names, max_query_bytes)
    for index, batch in enumerate(batches):
        query = " OR ".join(batch) + f" when:{lookback_days}d"
        response = None
        for attempt in range(2):
            response = httpx.get(
                GOOGLE_NEWS_ENDPOINT,
                params={"q": query, "hl": "ar", "gl": "EG", "ceid": "EG:ar"},
                headers={"User-Agent": _USER_AGENT},
                timeout=timeout,
                follow_redirects=True,
            )
            if response.status_code == 429 and attempt == 0:
                time.sleep(5.0)
                continue
            break
        response.raise_for_status()
        for item in parse_feed(response.text, lookback_days=lookback_days, limit=500):
            key = content_hash("", item["title"])
            if key in seen:
                continue
            seen.add(key)
            items.append(item)
        if index < len(batches) - 1 and batch_delay:
            time.sleep(batch_delay)

    return {
        stock.symbol: [
            item
            for item in items
            if is_relevant(item["title"], (stock.name_ar, stock.name), stock.symbol)
        ][:limit_per_stock]
        for stock in stocks
    }
