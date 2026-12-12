import math

import pytest
from sqlalchemy import delete

from app.database.session import SessionLocal
from app.models.entities import Position, Transaction
from app.services.portfolio import (
    FEE_RATE,
    START_CASH,
    execute_trade,
    portfolio_summary,
)


def _reset(db):
    db.execute(delete(Transaction))
    db.execute(delete(Position))
    db.commit()


def test_insufficient_cash_rejected(seeded_client):
    db = SessionLocal()
    try:
        _reset(db)
        with pytest.raises(ValueError) as exc:
            # 1,000,000 * 100 = 100M EGP >> 1M starting cash
            execute_trade(db, "COMI", "BUY", 1_000_000, 100.0)
        assert "غير كافٍ" in str(exc.value)
        # balance untouched after a rejected buy
        assert portfolio_summary(db)["cash"] == pytest.approx(START_CASH)
        _reset(db)
    finally:
        db.close()


@pytest.mark.parametrize("qty", [0, -5, math.nan, math.inf])
def test_invalid_quantity_rejected(seeded_client, qty):
    db = SessionLocal()
    try:
        _reset(db)
        with pytest.raises(ValueError):
            execute_trade(db, "COMI", "BUY", qty, 100.0)
    finally:
        db.close()


@pytest.mark.parametrize("price", [0, -1, math.nan, math.inf])
def test_invalid_price_rejected(seeded_client, price):
    db = SessionLocal()
    try:
        _reset(db)
        with pytest.raises(ValueError):
            execute_trade(db, "COMI", "BUY", 10, price)
    finally:
        db.close()


def test_buy_sell_fees_and_balances_consistent(seeded_client):
    db = SessionLocal()
    try:
        _reset(db)
        tx = execute_trade(db, "COMI", "BUY", 100, 10.0)
        buy_fee = round(100 * 10.0 * FEE_RATE, 2)
        assert tx["fee"] == pytest.approx(buy_fee)

        summary = portfolio_summary(db)
        assert summary["cash"] == pytest.approx(START_CASH - (100 * 10.0 + buy_fee), abs=0.01)
        pos = next(p for p in summary["positions"] if p["symbol"] == "COMI")
        assert pos["quantity"] == pytest.approx(100)
        # average cost includes the buy fee
        assert pos["avg_price"] == pytest.approx(round((100 * 10.0 + buy_fee) / 100, 2), abs=0.01)

        avg = (100 * 10.0 + buy_fee) / 100
        tx2 = execute_trade(db, "COMI", "SELL", 40, 12.0)
        sell_fee = round(40 * 12.0 * FEE_RATE, 2)
        assert tx2["fee"] == pytest.approx(sell_fee)
        assert tx2["realized_pnl"] == pytest.approx(round(40 * (12.0 - avg) - sell_fee, 2), abs=0.02)

        summary = portfolio_summary(db)
        expected_cash = (
            START_CASH
            - (100 * 10.0 + buy_fee)
            + (40 * 12.0 - sell_fee)
        )
        assert summary["cash"] == pytest.approx(expected_cash, abs=0.01)
        pos = next(p for p in summary["positions"] if p["symbol"] == "COMI")
        assert pos["quantity"] == pytest.approx(60)
        _reset(db)
    finally:
        db.close()


def test_cannot_oversell(seeded_client):
    db = SessionLocal()
    try:
        _reset(db)
        execute_trade(db, "COMI", "BUY", 10, 100.0)
        with pytest.raises(ValueError):
            execute_trade(db, "COMI", "SELL", 11, 110.0)
        _reset(db)
    finally:
        db.close()


def test_reset_restores_start_cash(seeded_client):
    db = SessionLocal()
    try:
        _reset(db)
        execute_trade(db, "COMI", "BUY", 50, 20.0)
        _reset(db)
        summary = portfolio_summary(db)
        assert summary["cash"] == pytest.approx(START_CASH)
        assert summary["positions"] == []
    finally:
        db.close()
