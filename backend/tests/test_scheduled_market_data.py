from datetime import datetime
from unittest.mock import Mock

from pytest import MonkeyPatch

from base.scheduler import daily_tasks


def test_daily_sentiment_fills_missing_trading_days_from_batch_source(monkeypatch: MonkeyPatch) -> None:
    dates = ["2026-12-03", "2026-12-04", "2026-12-07"]
    official = {"date": dates[1], "total_amount_yi": 100.0}
    missing = {"date": dates[2], "total_amount_yi": 110.0}
    existing = {"date": dates[0], "total_amount_yi": 90.0}

    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2026, 12, 7, 16)
    monkeypatch.setattr(daily_tasks, "datetime", clock)
    fetch_official = Mock(return_value=[official])
    monkeypatch.setattr(daily_tasks, "get_turnover_series", lambda: [existing])
    monkeypatch.setattr(daily_tasks, "fetch_market_turnover", fetch_official)
    monkeypatch.setattr(daily_tasks, "get_trade_days", lambda _start, _end: dates)
    batch_fetch = Mock(return_value=[existing, official, missing, {"date": "2026-12-08"}])
    monkeypatch.setattr(daily_tasks, "fetch_turnover_range", batch_fetch)
    monkeypatch.setattr(daily_tasks, "fetch_margin_series", lambda _start, _end: [])
    write_rows = Mock()
    monkeypatch.setattr(daily_tasks, "upsert_turnover", write_rows)

    result = daily_tasks.task_fetch_sentiment()

    batch_fetch.assert_called_once_with(dates[-1], dates[-1])
    assert fetch_official.call_args.kwargs["skip_dates"] == {dates[0]}
    write_rows.assert_called_once_with([missing])
    assert result["turnover"] == 2


def test_morning_reconciliation_uses_previous_trading_day(monkeypatch: MonkeyPatch) -> None:
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2026, 12, 7, 10, 5)
    monkeypatch.setattr(daily_tasks, "datetime", clock)
    last_trading_day = Mock(return_value="2026-12-04")
    monkeypatch.setattr(daily_tasks, "get_last_trading_day", last_trading_day)
    shares = Mock(return_value={"written": 17})
    sentiment = Mock(return_value={"turnover": 1, "margin": 1})
    monkeypatch.setattr(daily_tasks, "task_fetch_shares", shares)
    monkeypatch.setattr(daily_tasks, "task_fetch_sentiment", sentiment)

    daily_tasks.task_reconcile_disclosures()

    last_trading_day.assert_called_once_with("2026-12-06")
    shares.assert_called_once_with(target_date="2026-12-04")
    sentiment.assert_called_once_with(end_date="2026-12-04")


def test_share_refresh_repairs_missing_delta_on_an_existing_row(monkeypatch: MonkeyPatch) -> None:
    target = "2026-12-07"
    code = "510300"
    monkeypatch.setattr(daily_tasks, "ETFS", {code: {}})
    monkeypatch.setattr(daily_tasks, "get_shares_by_date", lambda _date: {code: {"delta_pct": None}})
    fetch = Mock(return_value={code: {"date": target, "shares_yi": 110.0, "delta_yi": 10.0, "delta_pct": 10.0}})
    monkeypatch.setattr(daily_tasks, "calc_share_delta", fetch)
    monkeypatch.setattr(daily_tasks.state, "_share_delta_cache", {})
    monkeypatch.setattr("base.store.daily_repo.get_by_code", lambda _code: [])
    write = Mock()
    monkeypatch.setattr(daily_tasks, "update_share_data", write)

    result = daily_tasks.task_fetch_shares(target_date=target)

    assert result == {"status": "updated", "shares_date": target}
    fetch.assert_called_once_with(target)
    assert write.call_args.args[:5] == (target, code, 110.0, 10.0, 10.0)
