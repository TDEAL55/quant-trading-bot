import json
from datetime import datetime, timezone

from monitoring_db import MonitoringDatabase
from monitoring_recorder import MonitoringRecorder
import dashboard_app
import dashboard_data
from dashboard_data import _attach_recorded_closed_trade_pl, _summarize_bot_closed_orders


class _ReadOnlyPaperBroker:
    def __init__(self, mode):
        assert mode == "PAPER"

    def get_account(self):
        return {
            "status": "ACTIVE",
            "portfolio_value": 11000.0,
            "equity": 11000.0,
            "last_equity": 10925.0,
            "day_pl": 75.0,
            "cash": 9000.0,
            "buying_power": 10000.0,
            "paper_endpoint_confirmed": True,
        }

    def get_positions(self):
        return {
            "AAPL": {
                "quantity": 2.0,
                "avg_price": 180.0,
                "current_price": 190.0,
                "market_value": 380.0,
                "unrealized_pl": 20.0,
            }
        }

    def get_open_orders(self):
        return []

    def get_order_history(self, limit=50):
        assert limit == 500
        return [
            {
                "order_id": "broker-1",
                "client_order_id": "qtb-1",
                "symbol": "AAPL",
                "side": "buy",
                "requested_quantity": 2.0,
                "filled_quantity": 2.0,
                "average_fill_price": 190.0,
                "status": "filled",
                "submitted_at": "2026-08-24T14:00:00+00:00",
                "updated_at": "2026-08-24T14:00:01+00:00",
            }
        ]

    def get_market_clock(self):
        return {
            "is_open": False,
            "timestamp": "2026-08-24T22:00:00+00:00",
            "next_open": "2026-08-25T13:30:00+00:00",
            "next_close": "2026-08-25T20:00:00+00:00",
            "source": "alpaca",
        }


class _ReadOnlyLiveBroker(_ReadOnlyPaperBroker):
    def __init__(self, mode):
        assert mode == "LIVE"

    def get_account(self):
        account = super().get_account()
        account["portfolio_value"] = 1164.95
        account["equity"] = 1164.95
        account["last_equity"] = 1164.95
        account["cash"] = 1164.95
        account["buying_power"] = 1164.95
        return account

    def get_positions(self):
        return {}

    def get_order_history(self, limit=50):
        assert limit == 500
        return []


def test_read_only_paper_account_fallback_builds_dashboard_snapshot():
    snapshot = dashboard_data._fetch_paper_account_snapshot(_ReadOnlyPaperBroker)

    assert snapshot["source"] == "alpaca_paper_read_only"
    assert snapshot["account_status"] == "ACTIVE"
    assert snapshot["open_positions"] == 1
    assert snapshot["unrealized_paper_pl"] == 20.0
    assert snapshot["pending_orders"] == 0
    assert snapshot["positions"][0]["symbol"] == "AAPL"
    assert snapshot["day_pl"] == 75.0
    assert snapshot["recent_orders"][0]["safe_order_status"] == "filled"
    assert snapshot["recent_orders"][0]["filled_quantity"] == 2.0
    assert snapshot["market_open"] is False
    assert snapshot["market_clock"]["source"] == "alpaca"


def test_live_dashboard_uses_live_read_only_account_and_service(tmp_path):
    state_path = tmp_path / "live-state.json"
    state_path.write_text(
        json.dumps({
            "last_cycle": {
                "status": "no_trade",
                "scan_summary": {
                    "universe_total_count": 7819,
                    "success_count": 50,
                    "error_count": 0,
                    "filtered_count_by_reason": {"overall score below minimum": 7},
                },
                "candidate_funnel": {
                    "evaluated_count": 1,
                    "near_misses": [{"symbol": "F", "reason": "position_size_below_one_share"}],
                },
                "live_exit_shadow": [{"symbol": "ECO", "mode": "SHADOW_ONLY"}],
                "live_exit_actions": [
                    {
                        "symbol": "ECO",
                        "status": "ratcheted",
                        "previous_stop_price": 70.0,
                        "new_stop_price": 74.0,
                        "orders_changed": True,
                    }
                ],
                "shadow_exit_trial_summary": {
                    "status": "available",
                    "mode": "SHADOW_ONLY",
                    "trial_count": 4,
                    "completed_count": 1,
                    "orders_changed": False,
                },
            }
        }),
        encoding="utf-8",
    )
    payload = dashboard_data.fetch_live_dashboard_payload(
        live_broker_factory=_ReadOnlyLiveBroker,
        service_probe=lambda name: name == "quant-bot-live-micro.service",
        state_path=state_path,
    )

    assert payload["dashboard_data_profile"] == "live-micro-account"
    assert payload["latest_run"]["trading_mode"] == "LIVE"
    assert payload["latest_run"]["bot_status"] == "healthy"
    assert payload["latest_account"]["source"] == "alpaca_live_read_only"
    assert payload["latest_account"]["portfolio_value"] == 1164.95
    assert payload["service_health"]["continuous_service_active"] is True
    assert payload["trade_review"]["metrics"]["number_of_trades"] == 0
    assert payload["trade_review"]["conclusions"]["loss_cause"] == "no_completed_losses_to_diagnose"
    assert payload["latest_scanner_run"]["symbol_count"] == 7819
    assert payload["scanner_rejections"][0]["reason"] == "position_size_below_one_share"
    assert payload["live_exit_shadow"][0]["mode"] == "SHADOW_ONLY"
    assert payload["live_exit_actions"][0]["status"] == "ratcheted"
    assert payload["shadow_exit_trial_summary"]["trial_count"] == 4
    assert payload["shadow_exit_trial_summary"]["orders_changed"] is False


def test_live_daily_cycle_report_does_not_infer_missing_days():
    report = dashboard_data.build_live_daily_cycle_report(
        {
            "daily_cycle_reports": {
                "2026-11-25": {
                    "date_et": "2026-11-25",
                    "total_cycles": 3,
                    "counts": {"market_closed": 2, "no_qualifying_setup": 1},
                    "reason_counts": {"regular_market_closed": 2},
                    "first_recorded_at": "2026-11-25T14:00:00+00:00",
                    "last_recorded_at": "2026-11-25T21:00:00+00:00",
                }
            }
        },
        now=datetime(2026, 11, 26, 18, 0, tzinfo=timezone.utc),
    )
    assert report["date_et"] == "2026-11-26"
    assert report["available"] is False
    assert report["total_cycles"] == 0
    assert report["last_observed_date_et"] == "2026-11-25"


def test_live_daily_cycle_report_exposes_candidate_rejections():
    report = dashboard_data.build_live_daily_cycle_report(
        {"daily_cycle_reports": {"2026-11-25": {
            "total_cycles": 2,
            "counts": {"no_qualifying_setup": 2},
            "candidate_scans": 2,
            "ranked_candidates": 3,
            "evaluated_candidates": 3,
            "empty_ranked_scans": 1,
            "candidate_rejection_counts": {"no_eligible_strategy_signal": 3},
            "signal_reason_counts": {"strategy_signal_not_buy": 2},
        }}},
        now=datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc),
    )
    assert report["candidate_scans"] == 2
    assert report["ranked_candidates"] == 3
    assert report["empty_ranked_scans"] == 1
    assert report["candidate_rejection_counts"] == {"no_eligible_strategy_signal": 3}
    assert report["signal_reason_counts"] == {"strategy_signal_not_buy": 2}


def test_live_broker_market_clock_overrides_stale_signal_state():
    payload = {
        "latest_run": {},
        "latest_success": {},
        "latest_signal": {"market_open": 1, "generated_signal": "HOLD"},
        "latest_account": {"market_open": False},
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [],
        "signal_history": [],
        "order_count_by_day": [],
    }

    view = dashboard_app.build_dashboard_view_model(payload)

    assert view["market_is_open"] is False
    assert view["market_status"]["label"] == "Closed"


def test_recorded_closed_trade_pl_populates_live_account_snapshot():
    account = {"source": "alpaca_paper_read_only", "portfolio_value": 10000.0}
    tuning = {"closed_trades": {"closed_trades": 3, "net_pnl": 142.75}}

    result = _attach_recorded_closed_trade_pl(account, tuning)

    assert result["realized_paper_pl"] == 142.75
    assert "realized_paper_pl" not in account


def test_filled_bot_orders_reconstruct_long_short_crypto_and_option_closes():
    orders = [
        {"order_id": "1", "client_order_id": "qtb-stock-buy", "symbol": "AAPL", "asset_class": "us_equity", "side": "buy", "filled_quantity": 2, "average_fill_price": 100, "status": "filled", "updated_at": "2026-08-01T10:00:00Z"},
        {"order_id": "2", "client_order_id": "qtb-exit-stock", "symbol": "AAPL", "asset_class": "us_equity", "side": "sell", "filled_quantity": 2, "average_fill_price": 110, "status": "filled", "updated_at": "2026-08-02T10:00:00Z"},
        {"order_id": "3", "client_order_id": "qtb-crypto-buy", "symbol": "BTC/USD", "asset_class": "crypto", "side": "buy", "filled_quantity": 0.01, "average_fill_price": 100000, "status": "filled", "updated_at": "2026-08-03T10:00:00Z"},
        {"order_id": "4", "client_order_id": "qtb-crypto-sell", "symbol": "BTC/USD", "asset_class": "crypto", "side": "sell", "filled_quantity": 0.01, "average_fill_price": 101000, "status": "filled", "updated_at": "2026-08-04T10:00:00Z"},
        {"order_id": "5", "client_order_id": "qtb-short", "symbol": "SBLK", "asset_class": "us_equity", "side": "sell", "filled_quantity": 3, "average_fill_price": 20, "status": "filled", "updated_at": "2026-08-05T10:00:00Z"},
        {"order_id": "6", "client_order_id": "qtb-exit-short", "symbol": "SBLK", "asset_class": "us_equity", "side": "buy", "filled_quantity": 3, "average_fill_price": 18, "status": "filled", "updated_at": "2026-08-06T10:00:00Z"},
        {"order_id": "7", "client_order_id": "manual-order", "symbol": "MSFT", "asset_class": "us_equity", "side": "buy", "filled_quantity": 1, "average_fill_price": 10, "status": "filled", "updated_at": "2026-08-07T10:00:00Z"},
    ]

    result = _summarize_bot_closed_orders(list(reversed(orders)))

    assert result["closed_trade_count"] == 3
    assert result["realized_paper_pl"] == 36.0


def test_recorded_database_closed_summary_is_the_all_time_source_of_truth():
    broker_account = {"closed_trade_count": 2, "realized_paper_pl": 50.0}
    tuning = {"closed_trades": {"closed_trades": 3, "net_pnl": 142.75}}
    result = _attach_recorded_closed_trade_pl(broker_account, tuning)
    assert result["closed_trade_count"] == 3
    assert result["realized_paper_pl"] == 142.75
    assert result["closed_trade_source"] == "strategy_closed_trades"

    fallback = _attach_recorded_closed_trade_pl({}, tuning)
    assert fallback["closed_trade_count"] == 3
    assert fallback["realized_paper_pl"] == 142.75


def test_broker_daily_pl_and_short_positions_render_clearly():
    payload = {
        "db_connected": True,
        "latest_run": {"bot_status": "healthy", "trading_mode": "PAPER"},
        "latest_success": {},
        "latest_signal": {"market_open": 1, "generated_signal": "HOLD"},
        "latest_account": {
            "portfolio_value": 10075.0,
            "last_equity": 10000.0,
            "day_pl": 75.0,
            "cash": 9000.0,
            "buying_power": 10000.0,
            "open_positions": 1,
            "unrealized_paper_pl": 18.0,
            "short_positions": 1,
            "source": "alpaca_paper_read_only",
            "positions": [
                {
                    "symbol": "SBLK",
                    "quantity": -18.0,
                    "average_entry_price": 20.0,
                    "current_price": 19.0,
                    "market_value": -342.0,
                    "unrealized_pl": 18.0,
                }
            ],
        },
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [],
        "signal_history": [],
        "order_count_by_day": [],
    }

    view = dashboard_app.build_dashboard_view_model(payload)
    summary = dashboard_app.build_compact_dashboard_summary(payload, view)

    assert view["today_pl"] == 75.0
    assert view["short_positions"] == 1
    assert summary["position_rows"][0]["Direction"] == "SHORT"
    assert summary["position_rows"][0]["Quantity"] == 18.0
    assert summary["short_position_count"] == 1


def test_dashboard_exposes_cash_adjustment_separately_from_trading_pl():
    payload = {
        "latest_run": {},
        "latest_success": {},
        "latest_signal": {},
        "latest_account": {
            "account_status": "ACTIVE",
            "portfolio_value": 1435.75,
            "equity": 1435.75,
            "last_equity": 1333.83,
            "account_balance_change": 101.92,
            "intraday_adjustments": 105.70,
            "day_pl": -3.78,
            "cash": 923.09,
            "buying_power": 923.09,
            "positions": [],
        },
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [],
        "signal_history": [],
        "order_count_by_day": [],
    }

    view = dashboard_app.build_dashboard_view_model(payload)

    assert view["today_pl"] == -3.78
    assert view["account_balance_change"] == 101.92
    assert view["intraday_adjustments"] == 105.70


def test_dashboard_queries_work_with_sample_sanitized_records(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'monitoring.db'}"
    recorder = MonitoringRecorder(database_url=db_url)
    recorder.run_id = "run-sample"
    recorder.ensure_schema()

    recorder.record_signal_snapshot(
        {
            "market_date": "2026-07-11",
            "market_open": True,
            "latest_market_data_timestamp": "2026-07-11T13:30:00+00:00",
            "symbol": "SPY",
            "latest_price": 600.12,
            "short_moving_average": 599.50,
            "long_moving_average": 597.10,
            "generated_signal": "BUY",
            "trade_or_skip_reason": "submitted",
            "daily_submitted_order_count": 1,
            "max_daily_orders": 3,
            "daily_submitted_notional": 10.0,
            "max_daily_submitted_notional": 30.0,
            "cooldown_status": "inactive",
            "duplicate_signal_status": "clear",
            "pending_order_status": "clear",
            "daily_loss_stop_status": "clear",
        }
    )
    recorder.record_account_snapshot(
        {
            "account_status": "ACTIVE",
            "portfolio_value": 1005.0,
            "cash": 995.0,
            "buying_power": 1000.0,
            "open_positions": 1,
            "unrealized_paper_pl": 5.0,
            "pending_orders": 0,
        }
    )
    recorder.record_order_event(
        {
            "market_date": "2026-07-11",
            "signal": "BUY",
            "submitted": True,
            "symbol": "SPY",
            "notional": 10.0,
            "safe_order_status": "accepted",
            "stop_reason": "submitted",
            "review_required": False,
            "safe_error_type": "",
            "safe_error_message": "",
            "order_id": "paper-order-xyz987654",
        }
    )
    recorder.finalize_run(
        {
            "run_timestamp": "2026-07-11T13:31:00+00:00",
            "market_date": "2026-07-11",
            "trading_mode": "PAPER",
            "market_status": "open",
            "bot_status": "healthy",
            "review_required": False,
            "stop_reason": "completed",
            "safe_error_type": "",
            "safe_error_message": "",
            "submitted": True,
            "symbol": "SPY",
            "notional": 10.0,
            "safe_order_status": "accepted",
        }
    )

    db = MonitoringDatabase(database_url=db_url)
    latest_run = db.fetch_latest_bot_run()
    latest_signal = db.fetch_latest_signal_snapshot()
    latest_account = db.fetch_latest_account_snapshot()
    orders = db.fetch_recent_order_events(limit=5)

    assert latest_run is not None
    assert latest_run["trading_mode"] == "PAPER"
    assert latest_signal is not None
    assert latest_signal["generated_signal"] == "BUY"
    assert latest_account is not None
    assert latest_account["account_status"] == "ACTIVE"
    assert len(orders) == 1
    assert "xyz987654" not in str(orders[0]["order_id_masked"])

    latest_success = db.fetch_latest_successful_run()
    payload = {
        "db_connected": True,
        "latest_run": latest_run,
        "latest_success": latest_success,
        "latest_signal": latest_signal,
        "latest_account": latest_account,
        "recent_runs": db.fetch_recent_runs(limit=20),
        "recent_orders": orders,
        "portfolio_history": list(reversed(db.fetch_portfolio_history(limit=50))),
        "signal_history": list(reversed(db.fetch_signal_history(limit=50))),
        "order_count_by_day": list(reversed(db.fetch_order_count_by_day(limit=50))),
    }
    view = dashboard_app.build_dashboard_view_model(payload)
    assert view["bot_health"]["label"] == "Healthy"
    assert view["market_status"]["label"] == "Open"
    assert view["generated_signal"] == "BUY"
    assert dashboard_app.format_currency(view["portfolio_value"]) == "$1,005.00"
    assert dashboard_app.format_currency(view["cash"]) == "$995.00"
    assert dashboard_app.format_currency(view["buying_power"]) == "$1,000.00"
    assert dashboard_app.format_currency(view["unrealized_paper_pl"]) == "$5.00"
    assert dashboard_app.format_currency(view["today_pl"]).startswith("$")
    assert dashboard_app.format_currency(view["total_pl"]).startswith("$")


def test_dashboard_view_model_handles_warning_error_and_market_closed_states():
    warning_payload = {
        "db_connected": True,
        "latest_run": {"bot_status": "warning", "review_required": 0, "trading_mode": "PAPER"},
        "latest_success": {},
        "latest_signal": {"market_open": 0, "generated_signal": "HOLD"},
        "latest_account": {},
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [],
        "signal_history": [],
        "order_count_by_day": [],
    }
    warning_view = dashboard_app.build_dashboard_view_model(warning_payload)
    assert warning_view["bot_health"]["label"] == "Warning"
    assert warning_view["market_status"]["label"] == "Closed"
    assert warning_view["generated_signal"] == "HOLD"
    assert warning_view["latest_spy_price"] == "Waiting for the next market-hours update"

    error_payload = {
        "db_connected": True,
        "latest_run": {"bot_status": "error", "review_required": 1, "trading_mode": "PAPER"},
        "latest_success": {},
        "latest_signal": {"market_open": 1, "generated_signal": "SELL"},
        "latest_account": {},
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [],
        "signal_history": [],
        "order_count_by_day": [],
    }
    error_view = dashboard_app.build_dashboard_view_model(error_payload)
    assert error_view["bot_health"]["label"] == "Error"
    assert error_view["generated_signal"] == "SELL"


def test_missing_account_snapshot_is_not_presented_as_zero_balance():
    payload = {
        "db_connected": True,
        "latest_run": {"bot_status": "warning", "trading_mode": "PAPER"},
        "latest_success": {},
        "latest_signal": {"market_open": 0, "generated_signal": "HOLD"},
        "latest_account": {},
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [],
        "signal_history": [],
        "order_count_by_day": [],
        "dashboard_data_profile": "original-paper",
    }

    view = dashboard_app.build_dashboard_view_model(payload)
    account_display = dashboard_app.build_account_display(view)

    assert view["account_data_available"] is False
    assert view["account_data_status"] == "Unavailable"
    assert view["dashboard_data_profile"] == "original-paper"
    assert account_display == {
        "portfolio_value": "Unavailable",
        "cash": "Unavailable",
        "buying_power": "Unavailable",
        "open_positions": "—",
    }


def test_account_display_is_shared_by_desktop_and_mobile_renderers():
    view = {
        "account_data_available": True,
        "portfolio_value": 299.47,
        "cash": 218.22,
        "buying_power": 196.76,
        "open_positions": 3,
    }

    assert dashboard_app.build_account_display(view) == {
        "portfolio_value": "$299.47",
        "cash": "$218.22",
        "buying_power": "$196.76",
        "open_positions": "3",
    }


def test_positive_and_negative_pl_formatting():
    history_payload = {
        "db_connected": True,
        "latest_run": {"bot_status": "healthy", "review_required": 0, "trading_mode": "PAPER"},
        "latest_success": {},
        "latest_signal": {"market_open": 1, "generated_signal": "BUY"},
        "latest_account": {"portfolio_value": 950.0, "cash": 950.0, "buying_power": 950.0, "unrealized_paper_pl": -50.0},
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [{"portfolio_value": 1000.0}, {"portfolio_value": 950.0}],
        "signal_history": [],
        "order_count_by_day": [],
    }
    view = dashboard_app.build_dashboard_view_model(history_payload)
    assert view["today_pl"] == -50.0
    assert view["total_pl"] == -50.0
    assert dashboard_app.format_currency(view["today_pl"]) == "-$50.00"


def test_total_pl_is_open_plus_closed_not_account_history_change():
    payload = {
        "db_connected": True,
        "latest_run": {"bot_status": "healthy", "trading_mode": "PAPER"},
        "latest_success": {},
        "latest_signal": {"market_open": 1, "generated_signal": "HOLD"},
        "latest_account": {
            "portfolio_value": 1050.0,
            "cash": 900.0,
            "buying_power": 900.0,
            "unrealized_paper_pl": 25.0,
            "realized_paper_pl": 40.0,
            "closed_trade_count": 2,
        },
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [{"portfolio_value": 1000.0}, {"portfolio_value": 1050.0}],
        "signal_history": [],
        "order_count_by_day": [],
    }

    view = dashboard_app.build_dashboard_view_model(payload)

    assert view["total_pl"] == 65.0
    assert view["bot_net_pl"] == 40.0
    assert view["account_change_since_tracking"] == 50.0


def test_bot_net_pl_uses_only_realized_closed_trade_profit_loss():
    payload = {
        "db_connected": True,
        "latest_run": {"bot_status": "healthy", "trading_mode": "PAPER"},
        "latest_success": {},
        "latest_signal": {"market_open": 1, "generated_signal": "HOLD"},
        "starting_account": {
            "snapshot_timestamp": "2026-08-01T13:30:00+00:00",
            "portfolio_value": 100000.0,
        },
        "paper_tuning": {
            "closed_trades_by_asset": {
                "stocks": {"closed_trades": 2, "net_pnl": 125.0},
                "crypto": {"closed_trades": 1, "net_pnl": 200.0},
                "options": {"closed_trades": 1, "net_pnl": -25.0},
            }
        },
        "latest_account": {
            "portfolio_value": 101250.25,
            "cash": 50000.0,
            "buying_power": 50000.0,
            "unrealized_paper_pl": 400.0,
            "realized_paper_pl": 300.0,
        },
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [
            {"portfolio_value": 100900.0},
            {"portfolio_value": 101250.25},
        ],
        "signal_history": [],
        "order_count_by_day": [],
    }

    view = dashboard_app.build_dashboard_view_model(payload)

    assert view["bot_starting_value"] == 100000.0
    assert view["bot_net_pl"] == 125.0
    assert view["stock_realized_pl"] == 125.0
    assert view["crypto_realized_pl"] == 200.0
    assert view["options_realized_pl"] == -25.0
    assert view["account_change_since_tracking"] == 1250.25
    assert view["total_pl"] == 700.0


def test_broker_sell_order_displays_locked_in_profit_loss():
    event = dashboard_data._broker_order_to_dashboard_event(
        {
            "order_id": "sell-1",
            "symbol": "AAPL",
            "asset_class": "us_equity",
            "side": "sell",
            "status": "filled",
            "filled_quantity": 2,
            "average_fill_price": 190,
            "updated_at": "2026-08-28T15:00:00Z",
        },
        {"net_pnl": 20.0, "percentage_return": 0.0588},
    )

    assert event["closed_trade"] is True
    assert event["realized_profit_loss"] == 20.0
    summary = dashboard_app.build_compact_dashboard_summary(
        {
            "latest_account": {"positions": []},
            "recent_orders": [event],
            "latest_scanner_run": {},
            "top_scanner_results": [],
        },
        {"trade_or_skip_reason": "Waiting"},
    )
    assert summary["order_rows"][0]["Realized P/L"] == "$20.00"


def test_filled_order_keeps_fill_time_after_bracket_is_updated():
    event = dashboard_data._broker_order_to_dashboard_event(
        {
            "symbol": "NWE", "side": "buy", "status": "filled",
            "submitted_at": "2026-10-12T14:00:00Z",
            "filled_at": "2026-10-12T14:00:03Z",
            "updated_at": "2026-11-02T20:41:31Z",
        }
    )
    assert event["event_timestamp"] == "2026-10-12T14:00:03Z"


def test_filled_order_without_fill_time_prefers_submission_over_later_bracket_update():
    event = dashboard_data._broker_order_to_dashboard_event(
        {
            "symbol": "NWE", "side": "buy", "status": "filled",
            "submitted_at": "2026-10-12T17:08:24Z",
            "updated_at": "2026-11-02T20:41:31Z",
        }
    )
    assert event["event_timestamp"] == "2026-10-12T17:08:24Z"


def test_order_feed_sorts_by_displayed_event_time():
    class UpdatedBracketBroker(_ReadOnlyPaperBroker):
        def get_order_history(self, limit=50):
            return [
                {
                    "order_id": "older-fill", "client_order_id": "qtb-older-fill",
                    "symbol": "NWE", "side": "buy", "status": "filled",
                    "submitted_at": "2026-10-12T17:08:24Z",
                    "filled_at": "2026-10-12T17:08:24Z",
                    "updated_at": "2026-11-02T20:41:31Z",
                },
                {
                    "order_id": "newer-fill", "client_order_id": "qtb-newer-fill",
                    "symbol": "OXY", "side": "buy", "status": "filled",
                    "submitted_at": "2026-10-27T14:58:51Z",
                    "filled_at": "2026-10-27T14:58:51Z",
                    "updated_at": "2026-10-27T14:58:51Z",
                },
            ]

    snapshot = dashboard_data._fetch_paper_account_snapshot(UpdatedBracketBroker)
    assert [order["symbol"] for order in snapshot["recent_orders"]] == ["OXY", "NWE"]


def test_order_feed_hides_unfilled_bracket_children_but_keeps_filled_exit():
    orders = [
        {
            "order_id": "parent",
            "client_order_id": "qtb-parent",
            "symbol": "ITUB",
            "asset_class": "us_equity",
            "side": "buy",
            "status": "filled",
            "safe_order_status": "filled",
            "quantity": 9,
            "filled_quantity": 9,
            "average_fill_price": 8.23,
            "order_type": "market",
            "event_timestamp": "2026-09-15T15:15:27Z",
        },
        {
            "order_id": "take-profit",
            "parent_order_id": "parent",
            "parent_client_order_id": "qtb-parent",
            "symbol": "ITUB",
            "asset_class": "us_equity",
            "side": "sell",
            "status": "new",
            "safe_order_status": "new",
            "quantity": 9,
            "filled_quantity": 0,
            "order_type": "limit",
            "event_timestamp": "2026-09-15T15:15:27Z",
        },
        {
            "order_id": "stop-loss",
            "parent_order_id": "parent",
            "parent_client_order_id": "qtb-parent",
            "symbol": "ITUB",
            "asset_class": "us_equity",
            "side": "sell",
            "status": "held",
            "safe_order_status": "held",
            "quantity": 9,
            "filled_quantity": 0,
            "order_type": "stop",
            "event_timestamp": "2026-09-15T15:15:26Z",
        },
    ]
    summary = dashboard_app.build_compact_dashboard_summary(
        {
            "latest_account": {"positions": []},
            "recent_orders": orders,
            "latest_scanner_run": {},
            "top_scanner_results": [],
        },
        {"trade_or_skip_reason": "Waiting"},
    )

    assert len(summary["order_rows"]) == 1
    assert summary["order_rows"][0]["Side"] == "BUY"
    assert summary["order_rows"][0]["Fill price"] == "$8.23"

    orders[1].update(status="filled", safe_order_status="filled", filled_quantity=9, average_fill_price=9.05)
    summary = dashboard_app.build_compact_dashboard_summary(
        {
            "latest_account": {"positions": []},
            "recent_orders": orders,
            "latest_scanner_run": {},
            "top_scanner_results": [],
        },
        {"trade_or_skip_reason": "Waiting"},
    )

    assert [row["Side"] for row in summary["order_rows"]] == ["BUY", "SELL"]
    assert summary["order_rows"][1]["Fill price"] == "$9.05"
