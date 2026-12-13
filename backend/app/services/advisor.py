"""Transparent decision-support advisor.

Ranks the latest stored signals and produces one best trade candidate with
explicit reasons, trade levels, position sizing and per-source evidence.
It never fabricates data: only stored prices, fundamentals, news and the
verification report feed the recommendation.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analysis.fundamental import analyze_fundamental
from app.core.config import get_settings
from app.models.entities import Fundamental, NewsItem, Position, PriceDaily, Stock
from app.services.config_store import get_setting, get_signal_config
from app.services.dashboard import latest_signals
from app.services.freshness import signal_state
from app.services.market_data import data_end_date, latest_index, latest_quotes
from app.services.news import news_availability
from app.services.verification import consumption_state

SENTIMENT_AR = {"positive": "إيجابية", "negative": "سلبية", "neutral": "محايدة"}
IMPACT_AR = {"high": "عالية", "medium": "متوسطة", "low": "منخفضة"}
ACTION_AR = {"BUY": "شراء", "SELL": "بيع", "HOLD": "انتظار"}
MAX_WEIGHT = 0.20


def _round(value: float | None, digits: int = 2) -> float | None:
    return None if value is None else round(float(value), digits)


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _verification_entry(verification: dict, symbol: str, reference_date=None) -> dict:
    entry = (verification.get("symbols") or {}).get(symbol) or {}
    consumed = consumption_state(verification, symbol, reference_date=reference_date)
    return {
        "available": bool(verification.get("available")),
        "ok": entry.get("ok"),
        "reason": consumed.get("reason"),
        "state": consumed["state"],
        "state_ar": consumed.get("state_ar"),
        "reference_verified": consumed["reference_verified"],
        # Reference verification never authorises execution on its own.
        "execution_eligible": False,
        "deviation_pct": entry.get("deviation_pct"),
        "report_age_minutes": consumed.get("report_age_minutes"),
        "at": verification.get("at"),
        "provider": verification.get("provider") or "tradingview",
    }


PROVIDER_AR = {"yahoo": "Yahoo Finance", "demo": "بيانات تجريبية", "younit": "EFG Hermes Younit"}


def _news_sources(db: Session, stock_id: int, limit: int = 3) -> list[dict]:
    rows = db.scalars(
        select(NewsItem)
        .where(NewsItem.stock_id == stock_id)
        .order_by(NewsItem.published_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "kind": "news",
            "title_ar": n.title,
            "source": n.source,
            "url": n.url,
            "published_at": _iso(n.published_at),
            "sentiment_ar": SENTIMENT_AR.get(n.sentiment, "محايدة"),
            "impact_ar": IMPACT_AR.get(n.impact, "منخفضة"),
        }
        for n in rows
    ]


def _fundamental_info(db: Session, stock_id: int) -> dict:
    row = db.scalar(
        select(Fundamental)
        .where(Fundamental.stock_id == stock_id)
        .order_by(Fundamental.as_of.desc())
        .limit(1)
    )
    snap = analyze_fundamental(row)
    return {
        "score": snap["score"],
        "available": snap["available"],
        "as_of": snap.get("as_of"),
        "period": snap.get("period"),
        "source": snap.get("source"),
        "note_ar": snap.get("note_ar"),
        "metrics": [m for m in snap["metrics"] if m["score"] is not None][:3],
    }


def _bars_info(db: Session, stock_id: int) -> tuple[int, date | None]:
    count, last = db.execute(
        select(func.count(PriceDaily.id), func.max(PriceDaily.date)).where(
            PriceDaily.stock_id == stock_id
        )
    ).one()
    return int(count or 0), last


def _position_plan(
    capital: float,
    risk_pct: float,
    entry_low: float | None,
    entry_high: float | None,
    stop: float | None,
) -> dict | None:
    if not entry_low or not entry_high or not stop:
        return None
    entry_mid = (entry_low + entry_high) / 2
    per_share = entry_mid - stop
    if per_share <= 0 or entry_mid <= 0:
        return None
    risk_budget = capital * risk_pct / 100
    shares = int(risk_budget // per_share)
    weight_cap = int((capital * MAX_WEIGHT) // entry_mid)
    capped = False
    if shares > weight_cap:
        shares = weight_cap
        capped = True
    if shares <= 0:
        return {
            "capital": round(capital, 2),
            "risk_pct": risk_pct,
            "risk_budget_egp": round(risk_budget, 2),
            "shares": 0,
            "cost_egp": 0.0,
            "entry_mid": round(entry_mid, 2),
            "risk_per_share": round(per_share, 2),
            "max_loss_egp": 0.0,
            "stop_distance_pct": round(per_share / entry_mid * 100, 2),
            "weight_pct": 0.0,
            "capped_by_weight": capped,
            "note_ar": "رأس المال المتاح لا يكفي لشراء سهم واحد ضمن حدود المخاطرة المحددة.",
        }
    cost = shares * entry_mid
    return {
        "capital": round(capital, 2),
        "risk_pct": risk_pct,
        "risk_budget_egp": round(risk_budget, 2),
        "shares": shares,
        "cost_egp": round(cost, 2),
        "entry_mid": round(entry_mid, 2),
        "risk_per_share": round(per_share, 2),
        "max_loss_egp": round(shares * per_share, 2),
        "stop_distance_pct": round(per_share / entry_mid * 100, 2),
        "weight_pct": round(cost / capital * 100, 2),
        "capped_by_weight": capped,
    }


def _holding_info(position: Position | None, close: float | None) -> dict | None:
    if position is None or position.quantity <= 0:
        return None
    price = close or position.avg_price
    value = price * position.quantity
    cost = position.avg_price * position.quantity
    return {
        "quantity": position.quantity,
        "avg_price": round(position.avg_price, 2),
        "current_price": round(price, 2),
        "cost_basis": round(cost, 2),
        "market_value": round(value, 2),
        "unrealized_pnl": round(value - cost, 2),
        "pnl_pct": round((value / cost - 1) * 100, 2) if cost else 0.0,
    }


def _sources(
    *,
    quote: dict,
    bars: int,
    last_bar: date | None,
    verification: dict,
    fundamental: dict,
    news: list[dict],
    config: dict,
    provider_name: str,
) -> list[dict]:
    sources: list[dict] = [
        {
            "kind": "prices",
            "title_ar": f"{PROVIDER_AR.get(provider_name.lower(), provider_name)} — أسعار يومية معدّلة",
            "detail_ar": (
                f"آخر إغلاق {quote.get('close', '—')} ج.م بتاريخ {last_bar or '—'} · "
                f"{bars} جلسة تاريخية · آخر جلسة موثقة في قاعدة البيانات."
            ),
        }
    ]
    if verification.get("available"):
        if verification.get("reference_verified") is True:
            detail = (
                "إغلاق آخر جلسة مطابق للمصدر الثاني (TradingView) خلال حد 0.5%، "
                "وأُعيد التحقق من حداثته ومحاذاة جلسته لحظة القراءة."
            )
        elif verification.get("state") == "MISMATCH":
            detail = (
                "تنبيه: إغلاق آخر جلسة لم يطابق TradingView "
                f"(فرق {verification.get('deviation_pct', '—')}%)؛ لا يُنصح بالتنفيذ قبل التطابق."
            )
        else:
            detail = (
                "لا يوجد تحقق ساري لهذا السهم: الحالة الحالية "
                f"{verification.get('state_ar') or 'غير متاحة'}؛ التنفيذ موقوف."
            )
        sources.append(
            {
                "kind": "verification",
                "title_ar": "TradingView — تحقق مستقل من الإغلاق",
                "detail_ar": detail,
                "at": verification.get("at"),
            }
        )
    else:
        sources.append(
            {
                "kind": "verification",
                "title_ar": "التحقق المستقل",
                "detail_ar": "تعذّر التحقق المستقل من الإغلاق في آخر دورة مزامنة.",
            }
        )
    if fundamental.get("available"):
        labels = "، ".join(f"{m['label_ar']}: {m['assessment_ar']}" for m in fundamental["metrics"])
        sources.append(
            {
                "kind": "fundamentals",
                "title_ar": "بيانات مالية — TradingView",
                "detail_ar": (
                    f"فترة {fundamental.get('period') or '—'} بتاريخ {fundamental.get('as_of') or '—'}: {labels}."
                ),
                "at": fundamental.get("as_of"),
            }
        )
    else:
        sources.append(
            {
                "kind": "fundamentals",
                "title_ar": "البيانات المالية الأساسية",
                "detail_ar": "غير متاحة لهذا السهم؛ اعتمد التقييم على التحليل الفني.",
            }
        )
    sources.extend(news)
    weights = (
        f"فني {round(config['weight_technical'] * 100)}% / "
        f"أساسي {round(config['weight_fundamental'] * 100)}% / "
        f"أخبار {round(config['weight_news'] * 100)}%"
    )
    sources.append(
        {
            "kind": "strategy",
            "title_ar": "محرك الإشارات — الأوزان والحدود",
            "detail_ar": (
                f"الأوزان: {weights} · حد الشراء {config['buy_threshold']} · "
                f"حد البيع {config['sell_threshold']} · حد السيولة "
                f"{float(config['min_avg_turnover']) / 1e6:,.1f} مليون ج.م يوميًا."
            ),
        }
    )
    return sources


def _candidate(
    db: Session,
    signal,
    stock: Stock,
    quote: dict,
    verification: dict,
    position: Position | None,
    capital: float,
    risk_pct: float,
    config: dict,
) -> dict:
    bars, last_bar = _bars_info(db, stock.id)
    fundamental = _fundamental_info(db, stock.id)
    news = _news_sources(db, stock.id)
    close = quote.get("close") or signal.price
    holding = _holding_info(position, close)

    plan = None
    if signal.action == "BUY":
        plan = _position_plan(
            capital, risk_pct, signal.entry_low, signal.entry_high, signal.stop_loss
        )

    entry_mid = (
        (signal.entry_low + signal.entry_high) / 2
        if signal.entry_low and signal.entry_high
        else None
    )
    stop_distance_pct = None
    if entry_mid and signal.stop_loss:
        if signal.action == "BUY":
            stop_distance_pct = round((entry_mid - signal.stop_loss) / entry_mid * 100, 2)
        else:
            stop_distance_pct = round((signal.stop_loss - entry_mid) / entry_mid * 100, 2)

    why: list[str] = []
    if signal.action == "BUY":
        why.append(
            f"درجة الإشارة {signal.total_score} من 100، فوق حد الشراء {config['buy_threshold']}."
        )
        scores = f"الفني {signal.technical_score}"
        if signal.fundamental_score is not None:
            scores += f" · الأساسي {signal.fundamental_score}"
        if signal.news_score is not None:
            scores += f" · الأخبار {signal.news_score}"
        why.append(f"توزيع الدرجة: {scores}.")
        if signal.risk_reward:
            why.append(f"العائد إلى المخاطرة {signal.risk_reward} وفق مستويات الخطة.")
        if stop_distance_pct:
            loss = plan["max_loss_egp"] if plan else None
            extra = f" أي خسارة محسوبة آنذاك ≈ {loss:,.0f} ج.م." if loss else ""
            why.append(f"وقف الخسارة يبعد {stop_distance_pct}% عن منتصف منطقة الدخول.{extra}")
    else:
        why.append(
            f"درجة الإشارة {signal.total_score} من 100، عند أو دون حد البيع {config['sell_threshold']}."
        )
        scores = f"الفني {signal.technical_score}"
        if signal.fundamental_score is not None:
            scores += f" · الأساسي {signal.fundamental_score}"
        if signal.news_score is not None:
            scores += f" · الأخبار {signal.news_score}"
        why.append(f"توزيع الدرجة: {scores}.")
        if holding:
            why.append(
                f"لديك مركز مفتوح: {holding['quantity']:,.0f} سهم بمتوسط "
                f"{holding['avg_price']} ج.م، والنتيجة الحالية غير المحققة "
                f"{holding['unrealized_pnl']:,.0f} ج.م ({holding['pnl_pct']}%)."
            )
        why.append("الإشارة تعني تخفيف التعرض أو الخروج، وليس بيعًا مكشوفًا.")

    order_ar = None
    if signal.action == "BUY" and plan and plan.get("shares"):
        order_ar = (
            f"شراء حتى {plan['shares']:,} سهم في نطاق "
            f"{signal.entry_low}–{signal.entry_high} ج.م (تكلفة ≈ {plan['cost_egp']:,.0f} ج.م)، "
            f"وقف عند {signal.stop_loss} ج.م، والهدف الأول {signal.target1} ج.م."
        )
    elif signal.action == "SELL" and holding:
        order_ar = (
            f"بيع/تخفيف حتى {holding['quantity']:,.0f} سهم (مركزك الحالي) قرب "
            f"{close} ج.م، مع إعادة التقييم بعد أي ارتداد قوي."
        )
    elif signal.action == "SELL":
        order_ar = (
            f"تخفيف التعرض لمن يملك السهم قرب {close} ج.م؛ مستويات الخطة "
            f"تساعد على تحديد منطقة إبطال الإشارة ({signal.stop_loss} ج.م)."
        )

    return {
        "symbol": stock.symbol,
        "name": stock.name,
        "name_ar": stock.name_ar,
        "sector": stock.sector,
        "sector_ar": stock.sector_ar,
        "action": signal.action,
        "total_score": signal.total_score,
        "technical_score": signal.technical_score,
        "fundamental_score": signal.fundamental_score,
        "news_score": signal.news_score,
        "price": close,
        "change_pct": quote.get("change_pct"),
        "volume": quote.get("volume"),
        "trend": signal.trend,
        "data_freshness": signal.data_freshness,
        "signal_at": _iso(signal.created_at),
        "verified": verification.get("reference_verified"),
        "verification_available": verification.get("available"),
        "entry_low": signal.entry_low,
        "entry_high": signal.entry_high,
        "stop_loss": signal.stop_loss,
        "target1": signal.target1,
        "target2": signal.target2,
        "risk_reward": signal.risk_reward,
        "stop_distance_pct": stop_distance_pct,
        "plans": plan,
        "holding": holding,
        "reasons": signal.reasons or [],
        "risks": signal.risks or [],
        "why_ar": why,
        "order_ar": order_ar,
        "fundamental": fundamental,
        "bars": bars,
        "last_bar_date": last_bar.isoformat() if last_bar else None,
        **signal_state(
            signal,
            reference_date=quote.get("date") or last_bar,
            max_stale_days=int(config["max_stale_days"]),
            verification_state=verification.get("state"),
            execution_grade=quote.get("execution_grade") is True,
        ),
        "sources": _sources(
            quote=quote,
            bars=bars,
            last_bar=last_bar,
            verification=verification,
            fundamental=fundamental,
            news=news,
            config=config,
            provider_name=str(get_setting(db, "last_sync", {}).get("provider") or get_settings().market_data_provider),
        ),
    }


def _market_context(
    db: Session, pairs: list[tuple], quotes: dict[int, dict], verification: dict, max_stale_days: int
) -> dict:
    changes = [q["change_pct"] for q in quotes.values() if "change_pct" in q]
    advancers = sum(1 for c in changes if c > 0)
    decliners = sum(1 for c in changes if c < 0)
    unchanged = len(changes) - advancers - decliners
    egx30 = latest_index(db, "EGX30")
    egx70 = latest_index(db, "EGX70")
    if egx30 and egx30["change_pct"] > 0.3 and advancers >= decliners:
        direction = "السوق يميل للصعود"
    elif egx30 and egx30["change_pct"] < -0.3 and decliners >= advancers:
        direction = "السوق يميل للهبوط"
    elif egx30 is None and changes and advancers >= decliners * 1.3:
        direction = "السوق يميل للصعود"
    elif egx30 is None and changes and decliners >= advancers * 1.3:
        direction = "السوق يميل للهبوط"
    else:
        direction = "السوق يتداول عرضيًا"
    states = [
        signal_state(
            sig,
            reference_date=quotes.get(st.id, {}).get("date"),
            max_stale_days=max_stale_days,
            verification_state=_verification_entry(
                verification, st.symbol, reference_date=quotes.get(st.id, {}).get("date")
            )["state"],
            execution_grade=quotes.get(st.id, {}).get("execution_grade") is True,
        )
        for sig, st in pairs
    ]
    counts = {
        "monitored": len(pairs),
        # Research counts are preserved; execution readiness is reported
        # separately so a blocked execution never hides a research call.
        "buy": sum(1 for s, state in zip(pairs, states) if state["research_actionable"] and s[0].action == "BUY"),
        "sell": sum(1 for s, state in zip(pairs, states) if state["research_actionable"] and s[0].action == "SELL"),
        "hold": sum(1 for state in states if state["state"] == "HOLD"),
        "expired": sum(1 for state in states if state["state"] in ("EXPIRED", "INVALIDATED")),
        "execution_ready": sum(1 for state in states if state["execution_eligible"]),
    }
    return {
        "direction_ar": direction,
        "advancers": advancers,
        "decliners": decliners,
        "unchanged": unchanged,
        "counts": counts,
        "indices": [i for i in (egx30, egx70) if i],
    }


def _positions_advice(
    db: Session,
    pairs: list[tuple],
    quotes: dict[int, dict],
    verification: dict,
    config: dict,
) -> list[dict]:
    positions = db.scalars(select(Position).where(Position.quantity > 0)).all()
    if not positions:
        return []
    latest = {st.id: sig for sig, st in pairs}
    stocks = {st.id: st for _, st in pairs}
    rows = []
    for p in positions:
        stock = stocks.get(p.stock_id)
        if stock is None:
            continue
        sig = latest.get(p.stock_id)
        quote = quotes.get(p.stock_id) or {}
        close = quote.get("close") or p.avg_price
        value = close * p.quantity
        cost = p.avg_price * p.quantity
        v_entry = _verification_entry(verification, stock.symbol, reference_date=quote.get("date"))
        sig_state = (
            signal_state(
                sig,
                reference_date=quote.get("date"),
                max_stale_days=int(config["max_stale_days"]),
                verification_state=v_entry.get("state"),
                execution_grade=quote.get("execution_grade") is True,
            )
            if sig is not None
            else None
        )
        severity = 3
        if sig_state is not None and sig_state["state"] in ("EXPIRED", "INVALIDATED"):
            action_ar = "مراقبة"
            note = "آخر إشارة لهذا السهم منتهية أو ملغاة؛ لا تُستخدم مستوياتها كتوصية حالية حتى تتحدث البيانات."
            severity = 2
        elif sig is not None and sig.action == "SELL":
            action_ar = "خروج/تخفيف"
            note = "الإشارة الحالية بيعية؛ راجع تقليل المركز أو الخروج الكامل."
            severity = 0
        elif sig is not None and sig.stop_loss and close <= sig.stop_loss:
            action_ar = "وقف الخسارة"
            note = f"السعر الحالي {close} ج.م عند/تحت وقف الخسارة {sig.stop_loss} ج.م."
            severity = 0
        elif sig is not None and sig.target1 and close >= sig.target1:
            action_ar = "تحصيل أرباح جزئي"
            note = f"السعر تجاوز الهدف الأول {sig.target1} ج.م؛ يُنصح ببيع جزء ورفع الوقف للباقي."
            severity = 1
        elif sig is not None:
            action_ar = "استمرار"
            note = (
                f"الإشارة الحالية {ACTION_AR.get(sig.action, sig.action)}؛ راقب وقف الخسارة عند "
                f"{sig.stop_loss or '—'} ج.م."
            )
            severity = 2
        else:
            action_ar = "مراقبة"
            note = "لا توجد إشارة محدثة لهذا السهم بعد؛ حدّث البيانات."
        rows.append(
            {
                "symbol": stock.symbol,
                "name_ar": stock.name_ar,
                "quantity": p.quantity,
                "avg_price": round(p.avg_price, 2),
                "current_price": round(close, 2),
                "cost_basis": round(cost, 2),
                "market_value": round(value, 2),
                "unrealized_pnl": round(value - cost, 2),
                "pnl_pct": round((value / cost - 1) * 100, 2) if cost else 0.0,
                "signal_action": sig.action if sig else None,
                "signal_state": sig_state["state"] if sig_state else None,
                "signal_state_ar": sig_state["state_ar"] if sig_state else None,
                "signal_actionable": sig_state["actionable"] if sig_state else False,
                "execution_eligible": sig_state["execution_eligible"] if sig_state else False,
                "stop_loss": sig.stop_loss if sig else None,
                "target1": sig.target1 if sig else None,
                "verified": v_entry.get("reference_verified"),
                "action_ar": action_ar,
                "note_ar": note,
                "severity": severity,
            }
        )
    rows.sort(key=lambda r: (r["severity"], -abs(r["unrealized_pnl"])))
    return rows


def advisor_payload(db: Session, capital: float = 100000.0, risk_pct: float = 1.0) -> dict:
    capital = max(1000.0, min(100_000_000.0, float(capital)))
    risk_pct = max(0.1, min(5.0, float(risk_pct)))
    config = get_signal_config(db)
    verification = get_setting(db, "tv_stock_verification", {})
    verification_summary = get_setting(db, "tv_verification", {})
    news_state = news_availability(db)
    sync = get_setting(db, "last_sync", {})
    cycle = get_setting(db, "last_cycle", {})

    pairs = latest_signals(db)
    quotes = latest_quotes(db, [st.id for _, st in pairs])
    positions = {
        p.stock_id: p
        for p in db.scalars(select(Position).where(Position.quantity > 0)).all()
    }

    buys: list[tuple] = []
    sells: list[tuple] = []
    for sig, stock in pairs:
        if sig.action not in ("BUY", "SELL"):
            continue
        if sig.entry_low is None or sig.entry_high is None or sig.stop_loss is None:
            continue
        quote = quotes.get(stock.id, {})
        entry = _verification_entry(verification, stock.symbol, reference_date=quote.get("date"))
        state = signal_state(
            sig,
            reference_date=quote.get("date"),
            max_stale_days=int(config["max_stale_days"]),
            verification_state=entry["state"],
            execution_grade=quote.get("execution_grade") is True,
        )
        # Keep the research BUY/SELL visible even when execution is blocked;
        # the candidate payload carries execution_eligible=False and reasons.
        if not state["research_actionable"]:
            continue
        (buys if sig.action == "BUY" else sells).append((sig, stock, entry))

    buys.sort(key=lambda t: t[0].total_score, reverse=True)
    # Held names with a sell signal take precedence, then the weakest score.
    sells.sort(key=lambda t: (0 if t[1].id in positions else 1, t[0].total_score))

    best_buy = None
    alternatives: list[dict] = []
    if buys:
        best_buy = _candidate(
            db,
            buys[0][0],
            buys[0][1],
            quotes.get(buys[0][1].id, {}),
            buys[0][2],
            positions.get(buys[0][1].id),
            capital,
            risk_pct,
            config,
        )
        for sig, stock, entry in buys[1:4]:
            alternatives.append(
                _candidate(
                    db,
                    sig,
                    stock,
                    quotes.get(stock.id, {}),
                    entry,
                    positions.get(stock.id),
                    capital,
                    risk_pct,
                    config,
                )
            )
        if alternatives:
            runner = alternatives[0]
            gap = round(best_buy["total_score"] - runner["total_score"], 1)
            rank = f"أعلى إشارة شراء موثقة اليوم بين {len(buys)} شركة؛ "
            if gap > 0.05:
                comparison = f"تتفوق على أقرب بديل ({runner['symbol']}) بفارق {gap} نقطة."
            else:
                comparison = f"وتعادل أقرب بديل ({runner['symbol']}) في الدرجة، ويُرجَّح بخطة أوضح."
            best_buy["why_ar"].append(rank + comparison)
        else:
            best_buy["why_ar"].append("أعلى إشارة شراء موثقة اليوم.")

    best_sell = None
    if sells:
        best_sell = _candidate(
            db,
            sells[0][0],
            sells[0][1],
            quotes.get(sells[0][1].id, {}),
            sells[0][2],
            positions.get(sells[0][1].id),
            capital,
            risk_pct,
            config,
        )
        best_sell["why_ar"].append("أقوى إشارة بيع/تخفيف موثقة اليوم.")

    settings = get_settings()
    has_live_fund = (
        db.scalar(select(Fundamental.id).where(Fundamental.is_demo.is_(False)).limit(1))
        is not None
    )
    data_status = {
        "last_update": sync.get("at"),
        "provider": settings.market_data_provider,
        "data_end_date": data_end_date(db).isoformat() if data_end_date(db) else None,
        "max_stale_days": int(config["max_stale_days"]),
        "last_cycle_ok": cycle.get("ok"),
        "verification": {
            "available": verification_summary.get("available", verification.get("available")),
            "verified": verification_summary.get("verified"),
            "total": verification_summary.get("total"),
            "at": verification_summary.get("at") or verification.get("at"),
        },
        "fundamentals_available": has_live_fund,
        "news": {
            "available": news_state.get("available"),
            "stored_total": news_state.get("stored_total"),
            "stocks_covered": news_state.get("stocks_covered"),
            "total_stocks": news_state.get("total_stocks"),
            "last_at": news_state.get("last_at"),
        },
    }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "capital": round(capital, 2),
        "risk_pct": risk_pct,
        "best_buy": best_buy,
        "best_sell": best_sell,
        "alternatives": alternatives,
        "positions_advice": _positions_advice(db, pairs, quotes, verification, config),
        "market": _market_context(db, pairs, quotes, verification, int(config["max_stale_days"])),
        "data_status": data_status,
        "hold_note_ar": (
            None
            if best_buy
            else "لا توجد اليوم إشارة شراء تستوفي شروط التحقق والحداثة والسيولة وخطة التداول. "
            "الانتظار أفضل من الدخول بلا سبب واضح."
        ),
        "methodology_ar": (
            "تُرتّب إشارات اليوم بعد استبعاد غير الموثّق والمنتهي (أقدم من حد الحداثة المعتمد)، ثم يُختار أعلى إشارة شراء "
            "وأقوى إشارة بيع/تخفيف. حجم المركز محسوب على رأس المال ومخاطرة الجلسة المدخلين: "
            "عدد الأسهم = ميزانية المخاطرة ÷ المسافة إلى وقف الخسارة، وبحد أقصى 20% من رأس المال "
            "في مركز واحد. تراجع كل توصية أسبابها ومصادرها قبل أي قرار."
        ),
        "disclaimer_ar": (
            "هذه مساعدة على القرار وليست نصيحة استثمارية مضمونة، ولا تنفيذًا لأوامر تداول. "
            "الدرجات احتمالية وليست وعودًا بالربح. أكّد السعر اللحظي في منصتك قبل التنفيذ، "
            "والتزم بوقف الخسارة مهما حدث."
        ),
    }
