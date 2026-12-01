from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

import dashboard_app


REPO_ROOT = Path(__file__).resolve().parents[1]


def test_password_protection_helper():
    assert dashboard_app.check_dashboard_password("abc", "abc") is True
    assert dashboard_app.check_dashboard_password("abc", "def") is False
    assert dashboard_app.check_dashboard_password("", "def") is False


def test_dashboard_app_auth_defaults_to_required(monkeypatch):
    monkeypatch.delenv("DASHBOARD_APP_AUTH_ENABLED", raising=False)
    monkeypatch.delenv("DASHBOARD_EXTERNAL_AUTH_ENABLED", raising=False)

    assert dashboard_app.dashboard_app_auth_required() is True


def test_dashboard_app_auth_skipped_only_with_external_auth(monkeypatch):
    monkeypatch.setenv("DASHBOARD_APP_AUTH_ENABLED", "false")
    monkeypatch.setenv("DASHBOARD_EXTERNAL_AUTH_ENABLED", "true")
    assert dashboard_app.dashboard_app_auth_required() is False

    monkeypatch.setenv("DASHBOARD_EXTERNAL_AUTH_ENABLED", "false")
    assert dashboard_app.dashboard_app_auth_required() is True


def test_paper_only_enforcement_blocks_live():
    with pytest.raises(RuntimeError, match="blocked in LIVE mode"):
        dashboard_app.enforce_paper_mode("LIVE")


def test_dashboard_code_has_no_write_capability():
    module_text = (REPO_ROOT / "dashboard_app.py").read_text(encoding="utf-8")
    assert dashboard_app.has_write_capability(module_text) is False


def test_portfolio_intelligence_panel_markers_exist():
    module_text = (REPO_ROOT / "dashboard_app.py").read_text(encoding="utf-8")
    assert "Proposed Portfolio" in module_text
    assert "Current vs Proposed Allocation" in module_text
    assert "Correlation Matrix" in module_text
    assert "PAPER DRY RUN" in module_text


def test_dashboard_allows_empty_database_reads(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'monitoring.db'}"
    db = dashboard_app.MonitoringDatabase(database_url=db_url)
    db.ensure_schema()

    assert db.fetch_latest_bot_run() is None
    assert db.fetch_recent_runs(limit=5) == []


def test_bot_health_state_labels():
    assert dashboard_app.classify_bot_health({"bot_status": "healthy", "review_required": 0}) == ("Healthy", "healthy")
    assert dashboard_app.classify_bot_health({"bot_status": "warning", "review_required": 0}) == ("Warning", "warning")
    assert dashboard_app.classify_bot_health({"bot_status": "error", "review_required": 0}) == ("Error", "error")
    assert dashboard_app.classify_bot_health({"bot_status": "healthy", "review_required": 1}) == ("Error", "error")


def test_market_closed_and_signal_state_labels():
    assert dashboard_app.classify_market_status({"market_open": 0}) == ("Closed", "neutral")
    assert dashboard_app.classify_market_status({"market_open": 1}) == ("Open", "healthy")
    assert dashboard_app.classify_signal("BUY") == ("BUY", "buy")
    assert dashboard_app.classify_signal("HOLD") == ("HOLD", "hold")
    assert dashboard_app.classify_signal("SELL") == ("SELL", "sell")


def test_currency_formatting():
    assert dashboard_app.format_currency(1234.5) == "$1,234.50"
    assert dashboard_app.format_currency("bad", default="$0.00") == "$0.00"


def test_fraction_percent_formatting():
    assert dashboard_app.format_fraction_percent(1 / 3) == "33.33%"
    assert dashboard_app.format_fraction_percent(0.45) == "45.00%"
    assert dashboard_app.format_fraction_percent(None) == "0.00%"


def test_daily_decision_rows_keep_outcomes_distinct():
    rows = dashboard_app.build_daily_decision_rows(
        {"counts": {"market_closed": 4, "risk_blocked": 2, "mixed_candidate_rejections": 5, "no_qualifying_setup": 3, "service_error": 1}}
    )
    assert {row["Outcome"]: row["Cycles"] for row in rows} == {
        "Market closed": 4,
        "Risk or entry gate blocked": 2,
        "Mixed signal and risk rejections": 5,
        "No qualifying setup": 3,
        "Order submitted": 0,
        "Broker rejected order": 0,
        "Service error": 1,
        "Other": 0,
    }


def test_daily_decision_report_explains_candidate_rejections(monkeypatch):
    class FakeStreamlit:
        def __init__(self):
            self.captions = []
            self.tables = []

        def markdown(self, value):
            pass

        def caption(self, value):
            self.captions.append(value)

        def dataframe(self, value):
            self.tables.append(value)

    fake = FakeStreamlit()
    monkeypatch.setattr(dashboard_app, "st", fake)
    dashboard_app.render_daily_decision_report({
        "dashboard_data_profile": "live-micro-account",
        "daily_cycle_report": {
            "available": True,
            "date_et": "2026-11-25",
            "total_cycles": 2,
            "candidate_scans": 2,
            "ranked_candidates": 3,
            "empty_ranked_scans": 1,
            "candidate_rejection_counts": {"no_eligible_strategy_signal": 3},
            "signal_reason_counts": {"strategy_signal_not_buy": 2},
        },
    })
    assert any("not distinct stocks or trades" in caption for caption in fake.captions)
    assert any("Candidate rejection" in row for table in fake.tables for row in table)
    assert any("Strategy signal check" in row for table in fake.tables for row in table)


def test_market_waiting_message_for_missing_values():
    assert dashboard_app.market_display_value(None, {"market_open": 0}) == "Waiting for the next market-hours update"
    assert dashboard_app.market_display_value(None, {"market_open": 1}) == "Waiting for the next market-hours update"


def test_empty_state_messages():
    payload = {"recent_runs": [], "recent_orders": [], "signal_history": []}
    view = {"open_positions": 0}
    messages = dashboard_app.empty_state_messages(payload, view)
    assert "No monitoring records available yet" in messages
    assert "No paper orders yet" in messages
    assert "No signal history yet" in messages
    assert "No open positions" in messages


def test_format_percent_and_mobile_layout_helpers():
    assert dashboard_app.format_percent(1.25) == "+1.25%"
    assert dashboard_app.format_percent(-1.25) == "-1.25%"
    assert dashboard_app.is_mobile_layout(320) is True
    assert dashboard_app.is_mobile_layout(1080) is False


def test_dashboard_timestamps_display_in_central_time():
    value = "2026-07-13T15:00:00+00:00"

    assert dashboard_app.format_timestamp_eastern(value) == "2026-07-13 10:00:00 AM CT"
    compact = dashboard_app.format_compact_timestamp(value)
    assert compact["time"] == "10:00 AM CT"
    assert compact["full"] == "2026-07-13 10:00:00 AM CT"


def test_mobile_dashboard_query_flag_is_explicit_and_tolerates_list_values(monkeypatch):
    monkeypatch.delenv("DASHBOARD_FORCE_MOBILE", raising=False)
    assert dashboard_app.mobile_dashboard_requested({"mobile": "1"}) is True
    assert dashboard_app.mobile_dashboard_requested({"mobile": ["true"]}) is True
    assert dashboard_app.mobile_dashboard_requested({"mobile": "0"}) is False
    assert dashboard_app.mobile_dashboard_requested({}) is False

    monkeypatch.setenv("DASHBOARD_FORCE_MOBILE", "true")
    assert dashboard_app.mobile_dashboard_requested({}) is True


def test_mobile_desktop_link_leaves_the_forced_mobile_route():
    module_text = (REPO_ROOT / "dashboard_app.py").read_text(encoding="utf-8")

    assert 'MOBILE_DESKTOP_URL = os.getenv("DASHBOARD_MOBILE_DESKTOP_URL", "/")' in module_text
    assert "html.escape(MOBILE_DESKTOP_URL, quote=True)" in module_text
    assert "href='?mobile=0'" not in module_text


def test_market_clock_open_and_closed_states():
    tz = ZoneInfo("America/New_York")
    open_dt = datetime(2026, 7, 13, 10, 0, 0, tzinfo=tz)
    closed_dt = datetime(2026, 7, 12, 10, 0, 0, tzinfo=tz)

    open_clock = dashboard_app.build_market_clock(open_dt)
    closed_clock = dashboard_app.build_market_clock(closed_dt)

    assert open_clock["label"] == "MARKET OPEN"
    assert open_clock["is_open"] is True
    assert open_clock["time_text"].endswith("09:00:00 AM CT")
    assert closed_clock["label"] == "MARKET CLOSED"
    assert closed_clock["is_open"] is False


def test_live_readiness_defaults_not_ready(monkeypatch):
    monkeypatch.setattr(dashboard_app, "load_live_readiness_report", lambda: {})
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("CONTINUOUS_RUNNER_DRY_RUN", "true")
    monkeypatch.setenv("PAPER_BROKER_BACKEND", "SIMULATED")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "test-pass")
    monkeypatch.delenv("DASHBOARD_PUBLIC_HTTPS_ENABLED", raising=False)

    snapshot = dashboard_app.build_live_readiness_snapshot(
        {
            "latest_run": {"trading_mode": "PAPER", "run_timestamp": "2026-07-12T15:00:00+00:00"},
            "latest_signal": {},
            "latest_account": {},
            "recent_orders": [],
        },
        {},
    )

    assert snapshot["overall_status"] == "NOT READY"


def test_live_readiness_uses_persisted_fourteen_day_report(monkeypatch):
    monkeypatch.setattr(
        dashboard_app,
        "load_live_readiness_report",
        lambda: {
            "status": "OBSERVING",
            "updated_at": "2026-08-25T20:00:00+00:00",
            "gates_passed": 18,
            "gates_total": 20,
            "matched_observation_days": 3,
            "observation_days_required": 14,
            "blockers": ["Separate LIVE credentials staged"],
            "gates": [
                {"id": "paper_mode", "name": "PAPER mode remains active", "category": "Isolation", "pass": True, "value": "PAPER"}
            ],
        },
    )

    snapshot = dashboard_app.build_live_readiness_snapshot({}, {})

    assert snapshot["overall_status"] == "14-DAY PAPER OBSERVATION IN PROGRESS"
    assert snapshot["matched_observation_days"] == 3
    assert snapshot["live_orders_blocked"] is True


def test_service_health_telemetry_handles_missing_data():
    telemetry = dashboard_app.build_service_health_telemetry(
        {
            "latest_run": {},
            "latest_scanner_run": {},
            "service_health": {},
            "db_connected": False,
        },
        {"account_status": "unknown"},
    )

    assert telemetry["database_availability"] == "Disconnected"
    assert telemetry["broker_connectivity"] == "Unavailable"
    assert telemetry["recent_error_count"] == 0


def test_monitor_status_redacts_secret_like_errors(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("CONTINUOUS_RUNNER_DRY_RUN", "true")
    snapshot = dashboard_app.build_monitor_status_snapshot(
        {
            "latest_run": {
                "trading_mode": "PAPER",
                "run_timestamp": "2026-07-12T15:00:00+00:00",
                "safe_error_message": "api_key=abc123secret",
            },
            "latest_signal": {},
            "latest_account": {},
            "recent_orders": [],
            "recent_runs": [
                {
                    "bot_status": "error",
                    "safe_error_message": "token=super-secret-token",
                }
            ],
        },
        {"bot_health": {"style": "warning"}},
    )
    assert "super-secret-token" not in str(snapshot.get("last_error"))
    assert "[REDACTED]" in str(snapshot.get("last_error"))


def test_monitor_status_reports_autonomous_paper_fields(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("CONTINUOUS_RUNNER_DRY_RUN", "false")
    monkeypatch.setenv("PAPER_EXECUTION_ENABLED", "true")
    monkeypatch.setenv("CONTROLLED_PAPER_VALIDATION", "false")
    monkeypatch.setenv("KILL_SWITCH", "false")

    snapshot = dashboard_app.build_monitor_status_snapshot(
        {
            "latest_run": {"trading_mode": "PAPER", "run_timestamp": "2026-07-12T15:00:00+00:00", "market_date": "2026-07-12"},
            "latest_signal": {"market_date": "2026-07-12"},
            "latest_account": {"open_positions": 2},
            "latest_scanner_run": {
                "started_at": "2026-07-12T14:58:00+00:00",
                "completed_at": "2026-07-12T15:00:00+00:00",
                "duration_seconds": 120.0,
                "symbol_count": 350,
                "eligible_count": 8,
            },
            "recent_orders": [
                {
                    "market_date": "2026-07-12",
                    "event_timestamp": "2026-07-12T15:00:30+00:00",
                    "submitted": 1,
                    "safe_order_status": "filled",
                }
            ],
            "scanner_rejections": [{"reason": "reward_risk_below_minimum"}],
            "recent_runs": [],
        },
        {"bot_health": {"style": "healthy"}},
    )

    assert snapshot.get("autonomous_paper_trading") == "ENABLED"
    assert snapshot.get("dry_run") == "OFF"
    assert snapshot.get("paper_execution") == "ENABLED"
    assert snapshot.get("controlled_validation") == "OFF"
    assert int(snapshot.get("orders_submitted_today") or 0) == 1
    assert int(snapshot.get("orders_filled_today") or 0) == 1
    assert int(snapshot.get("open_paper_positions") or 0) == 2


def test_monitor_status_reports_armed_live_submission_as_enabled(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "LIVE")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    monkeypatch.setenv("ALPACA_LIVE_ORDER_SUBMISSION_ENABLED", "true")
    monkeypatch.setenv("LIVE_KILL_SWITCH", "false")
    snapshot = dashboard_app.build_monitor_status_snapshot(
        {
            "latest_run": {
                "trading_mode": "LIVE",
                "run_timestamp": "2026-09-30T15:00:00+00:00",
                "bot_status": "healthy",
            },
            "latest_signal": {"market_open": True},
            "latest_account": {},
            "recent_orders": [],
            "recent_runs": [],
            "service_health": {"continuous_service_active": True},
        },
        {"bot_health": {"style": "healthy"}},
    )
    assert snapshot["live_order_submission"] == "ENABLED"
    assert snapshot["entry_submission"] == "ENABLED"
    assert snapshot["kill_switch"] == "OFF"


def test_live_monitor_counts_entries_without_bracket_exit_legs(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "LIVE")
    snapshot = dashboard_app.build_monitor_status_snapshot(
        {
            "latest_run": {"trading_mode": "LIVE", "run_timestamp": "2026-11-20T20:00:00+00:00"},
            "latest_signal": {"market_date": "2026-11-20", "market_open": True},
            "latest_account": {},
            "live_readiness": {"orders_submitted_today": 0},
            "recent_orders": [
                {"market_date": "2026-11-20", "side": "SELL", "client_order_id": "bracket-stop", "submitted": 1, "safe_order_status": "filled"},
                {"market_date": "2026-11-20", "side": "SELL", "client_order_id": "bracket-target", "submitted": 1, "safe_order_status": "canceled"},
                {"market_date": "2026-11-20", "side": "BUY", "client_order_id": "manual-buy", "submitted": 1, "safe_order_status": "filled"},
            ],
        },
        {"bot_health": {"style": "healthy"}},
    )
    assert snapshot["orders_requested_today"] == 0
    assert snapshot["orders_submitted_today"] == 0
    assert snapshot["orders_filled_today"] == 0


def test_monitor_status_uses_read_only_service_health_probe(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    snapshot = dashboard_app.build_monitor_status_snapshot(
        {
            "latest_run": {},
            "latest_signal": {},
            "latest_account": {},
            "recent_orders": [],
            "recent_runs": [],
            "service_health": {"continuous_service_active": True},
        },
        {"bot_health": {"style": "warning"}, "latest_safe_error_message": ""},
    )

    assert snapshot["bot_service"] == "RUNNING"


def test_compact_dashboard_summary_prioritizes_scan_positions_and_orders(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("CONTINUOUS_RUNNER_DRY_RUN", "false")
    monkeypatch.setenv("PAPER_EXECUTION_ENABLED", "true")
    payload = {
        "latest_run": {"trading_mode": "PAPER", "run_timestamp": "2026-07-12T15:00:00+00:00"},
        "latest_signal": {"trade_or_skip_reason": "risk checks completed"},
        "latest_account": {
            "positions": [
                {
                    "symbol": "JPM",
                    "quantity": 2,
                    "average_entry_price": 350,
                    "current_price": 352,
                    "market_value": 704,
                    "unrealized_pl": 4,
                }
            ]
        },
        "latest_scanner_run": {
            "status": "success",
            "symbol_count": 500,
            "eligible_count": 22,
            "duration_seconds": 160.7,
            "completed_at": "2026-07-12T15:00:00+00:00",
        },
        "top_scanner_results": [{"symbol": "MSI"}],
        "recent_orders": [],
        "recent_runs": [],
        "scanner_rejections": [],
        "service_health": {"continuous_service_active": True},
    }
    view = {
        "bot_health": {"style": "healthy"},
        "latest_safe_error_message": "",
        "trade_or_skip_reason": "risk checks completed",
    }

    summary = dashboard_app.build_compact_dashboard_summary(payload, view)

    assert summary["scan"]["symbols"] == 500
    assert summary["scan"]["eligible"] == 22
    assert summary["scan"]["top_candidate"] == "MSI"
    assert "risk checks" in summary["scan"]["outcome"]
    assert summary["position_rows"][0]["Symbol"] == "JPM"
    assert summary["position_rows"][0]["Open P/L"] == "$4.00"



def test_compact_dashboard_summary_explains_live_selection_rejection(monkeypatch):
    monkeypatch.setenv("TRADING_MODE", "LIVE")
    payload = {
        "latest_scanner_run": {
            "status": "no_trade",
            "symbol_count": 7771,
            "eligible_count": 1,
            "candidate_funnel": {
                "evaluated_count": 1,
                "rejection_counts": {"no_eligible_strategy_signal": 1},
            },
        },
        "latest_account": {"positions": []},
        "recent_orders": [],
    }

    summary = dashboard_app.build_compact_dashboard_summary(payload, {})

    assert "no eligible strategy signal (1)" in summary["scan"]["outcome"]
    assert "evaluated 1 candidates" in summary["scan"]["outcome"]


def test_stale_successful_run_does_not_report_running_service():
    payload = {
        "latest_run": {
            "run_timestamp": "2025-01-01T12:00:00+00:00",
            "bot_status": "healthy",
        },
        "latest_signal": {},
        "latest_account": {},
        "recent_orders": [],
        "recent_runs": [],
        "scanner_rejections": [],
        "service_health": {"continuous_service_active": False},
    }
    view = {"bot_health": {"style": "healthy"}, "latest_safe_error_message": ""}

    snapshot = dashboard_app.build_monitor_status_snapshot(payload, view)

    assert snapshot["bot_service"] == "STOPPED"


def test_portfolio_page_displays_short_direction_with_positive_quantity(monkeypatch):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(dashboard_app, "st", fake_st)
    monkeypatch.setattr(dashboard_app, "go", None)
    payload = {
        "latest_account": {
            "positions": [
                {
                    "symbol": "SBLK",
                    "asset_class": "us_equity",
                    "quantity": -18.0,
                    "average_entry_price": 20.0,
                    "current_price": 19.0,
                    "market_value": -342.0,
                    "unrealized_pl": 18.0,
                }
            ]
        },
        "portfolio_history": [],
        "order_count_by_day": [],
    }
    view = {
        "portfolio_value": 1000.0,
        "cash": 658.0,
        "buying_power": 658.0,
        "open_positions": 1,
        "unrealized_paper_pl": 18.0,
        "realized_paper_pl": 0.0,
        "today_pl": 18.0,
        "open_position_value": 342.0,
        "account_status": "Active",
    }

    dashboard_app.render_account_page(payload, view)

    tables = [call[1] for call in fake_st._calls if call[0] == "dataframe"]
    position_row = tables[-1][0]
    assert position_row["direction"] == "SHORT"
    assert position_row["quantity"] == 18.0


def test_paper_tuning_scorecard_uses_closed_trades_and_funnel_only():
    payload = {
        "latest_scanner_run": {"success_count": 100, "eligible_count": 22},
        "top_scanner_results": [
            {"symbol": "JPM", "sector": "Financial Services"},
            {"symbol": "AAA", "sector": "Unknown"},
        ],
        "paper_tuning": {
            "validation": {
                "orders_proposed": 10,
                "orders_submitted": 7,
                "orders_filled": 6,
                "reconciliation_failures": 1,
            },
            "closed_trades": {
                "closed_trades": 4,
                "winning_trades": 3,
                "net_pnl": 125.0,
                "expectancy": 31.25,
            },
        },
    }

    scorecard = dashboard_app.build_paper_tuning_scorecard(payload)

    assert [item["value"] for item in scorecard["metrics"]] == [100, 22, 10, 7, 6, 4]
    assert scorecard["win_rate"] == 0.75
    assert scorecard["expectancy"] == 31.25
    assert scorecard["sector_coverage"] == 0.5
    assert scorecard["evidence_status"] == "Collecting evidence (4/20 closed trades)"


def test_paper_tuning_scorecard_does_not_claim_results_without_closed_trades():
    scorecard = dashboard_app.build_paper_tuning_scorecard({})

    assert scorecard["closed_trades"] == 0
    assert scorecard["win_rate"] is None
    assert scorecard["expectancy"] is None
    assert scorecard["evidence_status"] == "Collecting evidence (0/20 closed trades)"


def test_action_reasons_explain_why_signals_did_not_become_orders():
    assert "no held coin" in dashboard_app.friendly_action_reason("no_crypto_order_selected")
    assert "risk-adjusted position cap" in dashboard_app.friendly_action_reason("option_premium_exceeds_position_cap")
    daily_reason = dashboard_app.friendly_action_reason("daily_loss_stop")
    assert "Daily account loss" in daily_reason
    assert "2%" not in daily_reason
    assert "existing exits stay active" in daily_reason
    assert "60-minute" in dashboard_app.friendly_action_reason("consecutive_loss_cooldown")


def test_dashboard_view_exposes_actual_account_pnl_guard_status():
    view = dashboard_app.build_dashboard_view_model(
        {
            "latest_account": {
                "equity": 97_500,
                "portfolio_value": 97_500,
                "last_equity": 100_000,
                "day_pl": -2_500,
                "positions": [],
            },
            "latest_run": {},
            "latest_success": {},
            "latest_signal": {},
            "starting_account": {},
            "portfolio_history": [],
            "signal_history": [],
            "recent_orders": [],
            "recent_runs": [],
            "paper_tuning": {},
            "crypto": {},
            "options": {},
        }
    )

    assert view["pnl_policy_status"] == "BLOCKED"
    assert view["pnl_policy_reason"] == "daily_loss_stop"
    assert view["pnl_policy"]["day_return_percent"] == -2.5
    assert dashboard_app.friendly_action_reason("crypto_take_profit") == "Crypto Take Profit"


def test_live_dashboard_guard_uses_effective_dollar_loss_limit(monkeypatch):
    monkeypatch.setenv("LIVE_DAILY_LOSS_STOP_PERCENT", "1")
    monkeypatch.setenv("LIVE_DAILY_LOSS_STOP_DOLLARS", "3")
    view = dashboard_app.build_dashboard_view_model(
        {
            "dashboard_data_profile": "live-micro-account",
            "latest_account": {
                "equity": 1873.34,
                "portfolio_value": 1873.34,
                "last_equity": 1879.64,
                "day_pl": -6.30,
                "positions": [],
            },
            "latest_run": {},
            "latest_success": {},
            "latest_signal": {},
            "starting_account": {},
            "portfolio_history": [],
            "signal_history": [],
            "recent_orders": [],
            "recent_runs": [],
            "paper_tuning": {},
            "crypto": {},
            "options": {},
        }
    )

    assert view["pnl_policy_status"] == "BLOCKED"
    assert view["pnl_policy"]["daily_loss_limit"] == 3.0
    assert view["pnl_policy"]["day_return_percent"] == pytest.approx(-0.33517, abs=0.001)


def test_signal_strength_meter_boundaries():
    weak = dashboard_app.build_signal_strength(0.01)
    strong = dashboard_app.build_signal_strength(9.0)

    assert weak["value"] >= 0.0
    assert strong["value"] == 1.0
    assert "Informational" in strong["description"]


class _FakeContainer:
    def __init__(self, streamlit_ref, button_return=False):
        self._st = streamlit_ref
        self._button_return = button_return

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def write(self, value):
        self._st._calls.append(("write", value))

    def markdown(self, value, unsafe_allow_html=False):
        self._st._calls.append(("markdown", value, unsafe_allow_html))

    def metric(self, label, value, delta=None):
        self._st._calls.append(("metric", label, value, delta))

    def title(self, value):
        self._st._calls.append(("title", value))

    def button(self, label, help=None, **kwargs):
        self._st._calls.append(("button", label, help, kwargs))
        return self._button_return

    def selectbox(self, label, options, **kwargs):
        self._st._calls.append(("selectbox", label, options, kwargs))
        key = kwargs.get("key")
        if key and key in self._st.session_state:
            return self._st.session_state[key]
        value = options[0]
        if key:
            self._st.session_state[key] = value
        return value

    def text_input(self, label, value="", type="default", **kwargs):
        self._st._calls.append(("container_text_input", label, value, type, kwargs))
        key = kwargs.get("key")
        if key:
            return self._st.session_state.get(key, value)
        return value

    def progress(self, value):
        self._st._calls.append(("container_progress", value))

    def caption(self, value):
        self._st._calls.append(("container_caption", value))


class _FakeStreamlit(_FakeContainer):
    def __init__(self, button_return=False):
        super().__init__(self, button_return=button_return)
        self._calls = []
        self.session_state = {}
        self.sidebar = _FakeContainer(self, button_return=button_return)
        self._button_return = button_return

    def set_page_config(self, **kwargs):
        self._calls.append(("set_page_config", kwargs))

    def text_input(self, label, type="default", key=None, **kwargs):
        self._calls.append(("text_input", label, type, key, kwargs))
        if key:
            return self.session_state.get(key, "test-pass")
        return "test-pass"

    def warning(self, message):
        self._calls.append(("warning", message))

    def error(self, message):
        self._calls.append(("error", message))

    def success(self, message):
        self._calls.append(("success", message))

    def stop(self):
        raise RuntimeError("stop called")

    def header(self, value):
        self._calls.append(("header", value))

    def subheader(self, value):
        self._calls.append(("subheader", value))

    def caption(self, value):
        self._calls.append(("caption", value))

    def columns(self, count):
        self._calls.append(("columns", count))
        if isinstance(count, int):
            size = count
        else:
            size = len(list(count))
        return [_FakeContainer(self, button_return=self._button_return) for _ in range(size)]

    def tabs(self, names):
        self._calls.append(("tabs", names))
        return [_FakeContainer(self, button_return=self._button_return) for _ in names]

    def radio(self, label, options, horizontal=False, key=None, **kwargs):
        self._calls.append(("radio", label, options, horizontal, key))
        if key and key in self.session_state:
            return self.session_state[key]
        value = options[0]
        if key:
            self.session_state[key] = value
        return value

    def progress(self, value):
        self._calls.append(("progress", value))

    def dataframe(self, value):
        self._calls.append(("dataframe", value))

    def line_chart(self, value):
        self._calls.append(("line_chart", value))

    def bar_chart(self, value):
        self._calls.append(("bar_chart", value))

    def plotly_chart(self, value, width="stretch"):
        self._calls.append(("plotly_chart", width))

    def info(self, message):
        self._calls.append(("info", message))

    def spinner(self, text):
        self._calls.append(("spinner", text))
        return _FakeContainer(self)

    def rerun(self):
        self._calls.append(("rerun",))

    def form(self, key, clear_on_submit=False):
        self._calls.append(("form", key, clear_on_submit))
        return _FakeContainer(self, button_return=self._button_return)

    def form_submit_button(self, label, **kwargs):
        self._calls.append(("form_submit_button", label, kwargs))
        return self._button_return

    def download_button(self, label, data, file_name=None, mime=None, key=None, disabled=False):
        self._calls.append(("download_button", label, file_name, mime, key, disabled, bool(data)))
        return False


def test_shadow_exit_trial_scorecard_normalizes_runner_summary_and_raw_fallback():
    scorecard = dashboard_app.build_shadow_exit_trial_scorecard(
        {
            "shadow_exit_trial_summary": {
                "trial_count": 12,
                "open_trial_count": 4,
                "activated_count": 7,
                "triggered_count": 3,
                "completed_count": 8,
                "actual_closed_count": 10,
                "comparable_count": 8,
                "censored_count": 2,
                "verified_observation_count": 10,
                "unverified_observation_count": 2,
                "coverage_percent": 83.33,
                "shadow_better_count": 5,
                "shadow_better_rate_percent": 62.5,
                "mean_delta_pnl": 4.25,
                "median_delta_pnl": 2.5,
                "avoided_drawdown": 31.0,
                "upside_forfeited": 7.5,
                "by_strategy": [{"strategy_id": "stock_trend_pullback_v3", "trial_count": 12}],
            },
            "live_exit_shadow": [{"symbol": "NVDA", "mode": "SHADOW_ONLY"}],
        }
    )

    assert scorecard["available"] is True
    assert scorecard["trial_count"] == 12
    assert scorecard["completed_count"] == 8
    assert scorecard["actual_closed_count"] == 10
    assert scorecard["comparable_count"] == 8
    assert scorecard["censored_count"] == 2
    assert scorecard["censoring_rate_percent"] == 20.0
    assert scorecard["coverage_percent"] == 83.33
    assert scorecard["mean_delta_pnl"] == 4.25
    assert scorecard["sample_sufficient"] is False
    assert scorecard["minimum_completed_trials"] == 30
    assert scorecard["by_strategy"][0]["strategy_id"] == "stock_trend_pullback_v3"

    raw_only = dashboard_app.build_shadow_exit_trial_scorecard(
        {"live_exit_shadow": [{"symbol": "NVDA", "mode": "SHADOW_ONLY"}]}
    )
    assert raw_only["should_render"] is True
    assert raw_only["available"] is False
    assert raw_only["status"] == "unavailable"
    assert raw_only["trial_count"] == 0
    assert raw_only["open_trial_count"] == 0
    assert raw_only["completed_count"] == 0


def test_shadow_exit_trial_scorecard_normalizes_canonical_strategy_mapping():
    scorecard = dashboard_app.build_shadow_exit_trial_scorecard(
        {
            "shadow_exit_trial_summary": {
                "trial_count": 2,
                "completed_count": 1,
                "actual_closed_count": 2,
                "comparable_count": 1,
                "censored_count": 1,
                "by_strategy": {
                    "stock_trend_pullback_v3": {
                        "trial_count": 2,
                        "completed_count": 1,
                        "actual_closed_count": 2,
                        "comparable_count": 1,
                        "censored_count": 1,
                        "mean_delta_pnl": 1.25,
                    }
                },
            }
        }
    )

    assert scorecard["by_strategy"] == [
        {
            "strategy_id": "stock_trend_pullback_v3",
            "trial_count": 2,
            "completed_count": 1,
            "actual_closed_count": 2,
            "comparable_count": 1,
            "censored_count": 1,
            "mean_delta_pnl": 1.25,
        }
    ]


def test_shadow_exit_trial_scorecard_requires_comparable_coverage_and_explicit_censoring():
    base = {
        "status": "available",
        "trial_count": 35,
        "actual_closed_count": 30,
        "completed_count": 30,
        "comparable_count": 30,
        "censored_count": 0,
        "verified_observation_count": 90,
        "unverified_observation_count": 10,
        "coverage_percent": 90.0,
    }

    ready = dashboard_app.build_shadow_exit_trial_scorecard({"shadow_exit_trial_summary": base})
    assert ready["evidence_ready"] is True
    assert ready["sample_sufficient"] is True
    assert ready["censoring_rate_percent"] == 0.0

    censored = dashboard_app.build_shadow_exit_trial_scorecard(
        {"shadow_exit_trial_summary": {**base, "actual_closed_count": 31, "censored_count": 1}}
    )
    assert censored["evidence_ready"] is True
    assert censored["no_hidden_censoring"] is True
    assert censored["censoring_rate_percent"] == pytest.approx(100 / 31)

    inconsistent = dashboard_app.build_shadow_exit_trial_scorecard(
        {"shadow_exit_trial_summary": {**base, "actual_closed_count": 31, "censored_count": 0}}
    )
    assert inconsistent["evidence_ready"] is False
    assert inconsistent["censoring_consistent"] is False
    assert inconsistent["no_hidden_censoring"] is False

    low_coverage = dashboard_app.build_shadow_exit_trial_scorecard(
        {"shadow_exit_trial_summary": {**base, "coverage_percent": 89.9}}
    )
    assert low_coverage["evidence_ready"] is False
    assert low_coverage["coverage_sufficient"] is False


@pytest.mark.parametrize("status", ["unavailable", "not_evaluated"])
def test_shadow_exit_trial_scorecard_unhealthy_status_never_uses_transient_rows(status):
    scorecard = dashboard_app.build_shadow_exit_trial_scorecard(
        {
            "shadow_exit_trial_summary": {"status": status, "error": "ledger read failed"},
            "live_exit_shadow": [{"symbol": "NVDA"}, {"symbol": "NWE"}],
        }
    )

    assert scorecard["should_render"] is True
    assert scorecard["available"] is False
    assert scorecard["trial_count"] == 0
    assert scorecard["open_trial_count"] == 0
    assert scorecard["evidence_ready"] is False
    assert scorecard["raw_rows"] == [{"symbol": "NVDA"}, {"symbol": "NWE"}]


def test_scanner_panel_renders_shadow_only_scorecard_sample_warning_and_raw_rows(monkeypatch):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(dashboard_app, "st", fake_st)
    raw_rows = [
        {
            "symbol": "NVDA",
            "mode": "SHADOW_ONLY",
            "trailing_action": "RATCHET_STOP_UP",
            "orders_changed": False,
        }
    ]
    dashboard_app.render_scanner_candidate_panel(
        {
            "latest_scanner_run": {},
            "top_scanner_results": [],
            "scanner_rejections": [],
            "scanner_sector_distribution": [],
            "live_exit_shadow": raw_rows,
            "shadow_exit_trial_summary": {
                "trial_count": 12,
                "open_trial_count": 4,
                "activated_count": 7,
                "triggered_count": 3,
                "completed_count": 8,
                "actual_closed_count": 10,
                "comparable_count": 8,
                "censored_count": 2,
                "verified_observation_count": 10,
                "unverified_observation_count": 2,
                "coverage_percent": 83.33,
                "shadow_better_count": 5,
                "shadow_better_rate_percent": 62.5,
                "mean_delta_pnl": 4.25,
                "median_delta_pnl": 2.5,
                "avoided_drawdown": 31.0,
                "upside_forfeited": 7.5,
                "by_strategy": [
                    {
                        "strategy_id": "stock_trend_pullback_v3",
                        "trial_count": 12,
                        "completed_count": 8,
                        "actual_closed_count": 10,
                        "comparable_count": 8,
                        "censored_count": 2,
                        "coverage_percent": 83.33,
                        "shadow_better_count": 5,
                        "shadow_better_rate_percent": 62.5,
                        "mean_delta_pnl": 4.25,
                    }
                ],
            },
        }
    )

    rendered_text = " ".join(str(call[1]) for call in fake_st._calls if call[0] in {"markdown", "warning", "caption"})
    assert "Shadow Exit Trial Scorecard — SHADOW ONLY" in rendered_text
    assert "read-only" in rendered_text
    assert "Evidence checkpoint not met" in rendered_text
    assert "8/30 comparable completed trials" in rendered_text
    assert "2 censored closed trials" in rendered_text
    assert "never authorizes live exit enforcement" in rendered_text
    assert not any(call[0] == "button" for call in fake_st._calls)

    dataframes = [call[1] for call in fake_st._calls if call[0] == "dataframe"]
    assert any(rows and rows[0].get("Strategy") == "stock_trend_pullback_v3" for rows in dataframes)
    assert raw_rows in dataframes


def test_public_shadow_exit_rows_omit_internal_broker_identifiers():
    rows = dashboard_app.build_public_shadow_exit_rows(
        [
            {
                "symbol": "NVDA",
                "recommendation": "HOLD",
                "parent_order_id": "broker-parent-id",
                "parent_client_order_id": "broker-client-id",
                "protective_stop_order_id": "broker-stop-id",
            }
        ]
    )

    assert rows == [{"symbol": "NVDA", "recommendation": "HOLD"}]


@pytest.mark.parametrize(
    ("status", "expected_fragment"),
    [("unavailable", "Ledger detail: disk read failed"), ("not_evaluated", "NOT EVALUATED")],
)
def test_scanner_panel_warns_when_durable_shadow_ledger_is_unhealthy_and_keeps_raw_rows(
    monkeypatch, status, expected_fragment
):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(dashboard_app, "st", fake_st)
    raw_rows = [{"symbol": "NVDA", "mode": "SHADOW_ONLY"}]

    dashboard_app.render_scanner_candidate_panel(
        {
            "latest_scanner_run": {},
            "top_scanner_results": [],
            "scanner_rejections": [],
            "scanner_sector_distribution": [],
            "live_exit_shadow": raw_rows,
            "shadow_exit_trial_summary": {
                "status": status,
                "error": "disk read failed" if status == "unavailable" else "",
            },
        }
    )

    rendered_text = " ".join(
        str(call[1]) for call in fake_st._calls if call[0] in {"markdown", "warning", "error", "caption"}
    )
    assert "No durable trial counts or outcome evidence" in rendered_text
    assert expected_fragment in rendered_text
    assert "transient diagnostics" in rendered_text
    assert "never authorizes live exit enforcement" in rendered_text
    dataframes = [call[1] for call in fake_st._calls if call[0] == "dataframe"]
    assert raw_rows in dataframes


class _FakeDatabase:
    def __init__(self, database_url=None):
        self.enabled = True

    def ensure_schema(self):
        return None

    def fetch_latest_bot_run(self):
        return {
            "run_id": "run-ui",
            "run_timestamp": "2026-07-12T15:00:00+00:00",
            "trading_mode": "PAPER",
            "bot_status": "healthy",
            "review_required": 0,
            "stop_reason": "completed",
            "safe_error_message": "",
            "market_status": "open",
            "submitted": 1,
            "symbol": "SPY",
            "notional": 10.0,
            "safe_order_status": "accepted",
        }

    def fetch_latest_successful_run(self):
        return {
            "run_timestamp": "2026-07-12T15:00:00+00:00",
        }

    def fetch_latest_signal_snapshot(self):
        return {
            "market_open": 1,
            "latest_market_data_timestamp": "2026-07-12T14:59:00+00:00",
            "latest_price": 601.23,
            "short_moving_average": 600.5,
            "long_moving_average": 598.4,
            "generated_signal": "BUY",
            "trade_or_skip_reason": "submitted",
            "daily_submitted_order_count": 1,
            "daily_submitted_notional": 10.0,
            "cooldown_status": "inactive",
            "duplicate_signal_status": "clear",
            "pending_order_status": "clear",
            "daily_loss_stop_status": "clear",
        }

    def fetch_latest_account_snapshot(self):
        return {
            "account_status": "ACTIVE",
            "portfolio_value": 1005.0,
            "cash": 995.0,
            "buying_power": 1000.0,
            "unrealized_paper_pl": 5.0,
            "open_positions": 1,
        }

    def fetch_recent_runs(self, limit=100):
        return [self.fetch_latest_bot_run()]

    def fetch_recent_order_events(self, limit=100):
        return [
            {
                "run_id": "run-ui",
                "signal": "BUY",
                "submitted": 1,
                "symbol": "SPY",
                "safe_order_status": "accepted",
                "stop_reason": "submitted",
                "review_required": 0,
                "safe_error_message": "",
                "order_id_masked": "pa***12",
            }
        ]

    def fetch_portfolio_history(self, limit=500):
        return [
            {"snapshot_timestamp": "2026-07-12T14:50:00+00:00", "portfolio_value": 1000.0, "unrealized_paper_pl": 0.0},
            {"snapshot_timestamp": "2026-07-12T15:00:00+00:00", "portfolio_value": 1005.0, "unrealized_paper_pl": 5.0},
        ]

    def fetch_signal_history(self, limit=500):
        return [
            {"snapshot_timestamp": "2026-07-12T15:00:00+00:00", "generated_signal": "BUY"},
        ]

    def fetch_order_count_by_day(self, limit=120):
        return [{"market_date": "2026-07-12", "submitted_count": 1}]


def test_render_dashboard_executes_all_sections_with_populated_data(monkeypatch):
    fake_st = _FakeStreamlit()
    monkeypatch.setattr(dashboard_app, "st", fake_st)
    monkeypatch.setattr(dashboard_app, "_cached_payload", lambda database_url: {
        "db_connected": True,
        "latest_run": _FakeDatabase().fetch_latest_bot_run(),
        "latest_success": _FakeDatabase().fetch_latest_successful_run(),
        "latest_signal": _FakeDatabase().fetch_latest_signal_snapshot(),
        "latest_account": _FakeDatabase().fetch_latest_account_snapshot(),
        "recent_runs": _FakeDatabase().fetch_recent_runs(),
        "recent_orders": _FakeDatabase().fetch_recent_order_events(),
        "portfolio_history": list(reversed(_FakeDatabase().fetch_portfolio_history())),
        "signal_history": [
            {"snapshot_timestamp": "2026-07-12T14:45:00+00:00", "latest_price": 600.4, "short_moving_average": 599.9, "long_moving_average": 598.8, "generated_signal": "HOLD"},
            {"snapshot_timestamp": "2026-07-12T15:00:00+00:00", "latest_price": 601.2, "short_moving_average": 600.5, "long_moving_average": 598.4, "generated_signal": "BUY"},
        ],
        "order_count_by_day": list(reversed(_FakeDatabase().fetch_order_count_by_day())),
    })
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.delenv("DASHBOARD_PASSWORD", raising=False)
    monkeypatch.setenv("DASHBOARD_APP_AUTH_ENABLED", "false")
    monkeypatch.setenv("DASHBOARD_EXTERNAL_AUTH_ENABLED", "true")

    dashboard_app.render_dashboard(database_url="postgresql://example")

    nav_calls = [call for call in fake_st._calls if call[0] == "radio" and call[1] == "Navigate"]
    assert nav_calls
    assert nav_calls[0][2] == ["Overview", "Portfolio", "Orders", "Strategy", "Performance"]
    assert nav_calls[0][3] is True
    assert all("trade" not in str(page).lower() for page in nav_calls[0][2])

    build_markers = [call for call in fake_st._calls if call[0] == "markdown" and dashboard_app.UI_BUILD_LABEL in call[1]]
    assert len(build_markers) == 1
    assert not any(call[0] == "markdown" and "<div class='dq-skeleton'>" in call[1] for call in fake_st._calls)
    assert not any(call[0] == "text_input" and call[1] == "Dashboard Password" for call in fake_st._calls)
    assert "Access denied" not in str(fake_st._calls)


def test_refresh_calls_cache_clear_and_rerun_without_trading_actions(monkeypatch):
    fake_st = _FakeStreamlit(button_return=True)
    monkeypatch.setattr(dashboard_app, "st", fake_st)
    monkeypatch.setattr(dashboard_app, "_cached_payload", lambda database_url: {
        "db_connected": True,
        "latest_run": {},
        "latest_success": {},
        "latest_signal": {},
        "latest_account": {},
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [],
        "signal_history": [],
        "order_count_by_day": [],
    })
    monkeypatch.setenv("TRADING_MODE", "PAPER")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "test-pass")
    fake_st.session_state["dashboard_authenticated"] = True

    class _CacheData:
        @staticmethod
        def clear():
            fake_st._calls.append(("cache_clear",))

    fake_st.cache_data = _CacheData()
    dashboard_app.render_dashboard(database_url="postgresql://example")

    assert any(call[0] == "cache_clear" for call in fake_st._calls)
    assert any(call[0] == "rerun" for call in fake_st._calls)


def test_authenticated_state_hides_password_input(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_authenticated"] = True
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    assert dashboard_app._ensure_authenticated("test-pass") is True
    assert not any(call[0] == "text_input" and call[1] == "Dashboard Password" for call in fake_st._calls)


def test_successful_authentication_clears_password_and_reruns(monkeypatch):
    fake_st = _FakeStreamlit(button_return=True)
    fake_st.session_state["dashboard_password_input"] = "test-pass"
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    assert dashboard_app._ensure_authenticated("test-pass") is True
    assert fake_st.session_state.get("dashboard_authenticated") is True
    assert fake_st.session_state.get("dashboard_password_clear_requested") is True
    assert any(call[0] == "rerun" for call in fake_st._calls)
    assert "test-pass" not in str(fake_st._calls)


def test_hold_and_market_closed_are_neutral_in_status_bar():
    payload = {"db_connected": True, "latest_run": {"run_timestamp": "2026-07-12T15:00:00+00:00"}}
    view = {"generated_signal": "HOLD"}
    clock = {"is_open": False, "countdown": "17:22:00"}

    items = dashboard_app.build_status_bar_items(payload, view, clock)
    market = next(item for item in items if item["label"].startswith("MARKET"))
    signal = next(item for item in items if item["label"].startswith("CURRENT SIGNAL"))
    countdown = next(item for item in items if item["label"].startswith("NEXT OPEN IN"))

    assert market["label"] == "MARKET CLOSED"
    assert market["style"] == "neutral"
    assert signal["label"] == "CURRENT SIGNAL: HOLD"
    assert signal["style"] == "neutral"
    assert countdown["label"] == "NEXT OPEN IN 17H 22M"


def test_notification_builder_and_empty_positions_state():
    payload = {
        "db_connected": True,
        "latest_run": {"run_timestamp": "2026-07-12T15:00:00+00:00", "bot_status": "healthy", "review_required": 0, "trading_mode": "PAPER"},
        "latest_success": {"run_timestamp": "2026-07-12T15:00:00+00:00"},
        "latest_signal": {"market_open": 1, "generated_signal": "HOLD", "daily_submitted_order_count": 0, "daily_submitted_notional": 0.0},
        "latest_account": {"portfolio_value": 1000.0, "cash": 1000.0, "buying_power": 1000.0, "open_positions": 0, "account_status": "ACTIVE"},
        "recent_runs": [],
        "recent_orders": [
            {"submitted": 0, "stop_reason": "daily order limit reached", "event_timestamp": "2026-07-12T15:00:00+00:00", "signal": "BUY", "safe_order_status": "blocked", "symbol": "SPY"}
        ],
        "portfolio_history": [{"portfolio_value": 1000.0}],
        "signal_history": [],
        "order_count_by_day": [],
    }
    view = dashboard_app.build_dashboard_view_model(payload)
    notices = dashboard_app.build_notification_items(payload, view)
    assert any(item["severity"] == "Warning" for item in notices)
    assert view["open_position_value"] == 0.0


def test_disconnected_database_payload_is_safe(monkeypatch):
    class _BrokenDb:
        def __init__(self, database_url=None):
            self.enabled = True

        def ensure_schema(self):
            raise RuntimeError("db unavailable")

    monkeypatch.setattr(dashboard_app, "MonitoringDatabase", _BrokenDb)
    payload = dashboard_app._fetch_payload_uncached("sqlite:///ignore.db")
    assert payload["db_connected"] is False
    assert payload["recent_orders"] == []


def test_initialize_session_state_preserves_existing_values(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_page"] = "Strategy"
    fake_st.session_state["dashboard_theme"] = "Black Terminal"
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    dashboard_app.initialize_dashboard_session_state()

    assert fake_st.session_state["dashboard_page"] == "Strategy"
    assert fake_st.session_state["dashboard_theme"] == "Black Terminal"
    assert fake_st.session_state["dashboard_timeframe"] == "1D"


def test_live_scan_failure_is_visible_even_when_service_runs():
    assert dashboard_app.live_scan_blocked({
        "latest_run": {"trading_mode": "LIVE", "bot_status": "healthy",
                       "stop_reason": "stock_universe_unavailable_RuntimeError"}
    })
    assert not dashboard_app.live_scan_blocked({
        "latest_run": {"trading_mode": "LIVE", "bot_status": "healthy",
                       "stop_reason": "regular_market_closed"}
    })


def test_refresh_button_sets_force_refresh_without_page_reset(monkeypatch):
    fake_st = _FakeStreamlit(button_return=True)
    fake_st.session_state["dashboard_page"] = "Strategy"
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    dashboard_app.render_header({"db_connected": True, "latest_run": {}}, {"generated_signal": "HOLD"})

    assert fake_st.session_state.get("dashboard_force_refresh") is True
    assert fake_st.session_state.get("dashboard_page") == "Strategy"


def test_mobile_refresh_button_is_visible_and_reload_is_read_only(monkeypatch):
    fake_st = _FakeStreamlit(button_return=True)
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    class _CacheData:
        @staticmethod
        def clear():
            fake_st._calls.append(("cache_clear",))

    fake_st.cache_data = _CacheData()
    dashboard_app.render_mobile_command_center(
        {"latest_account": {}},
        {
            "account_data_available": True,
            "dashboard_data_profile": "paper-micro",
            "market_is_open": False,
        },
    )

    refresh_calls = [call for call in fake_st._calls if call[0] == "button" and call[1] == "Refresh dashboard"]
    assert refresh_calls
    assert refresh_calls[0][3]["key"] == "mobile_dashboard_refresh_button"
    assert refresh_calls[0][3]["width"] == "stretch"
    assert any(call[0] == "cache_clear" for call in fake_st._calls)
    assert any(call[0] == "rerun" for call in fake_st._calls)
    assert fake_st.session_state.get("dashboard_force_refresh") is True
    assert fake_st.session_state.get("dashboard_last_manual_refresh_status") == "Mobile dashboard data refreshed"


def test_timeframe_uses_persisted_session_state(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_timeframe"] = "5D"
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    payload = {
        "db_connected": True,
        "signal_history": [
            {"snapshot_timestamp": "2026-07-12T14:45:00+00:00", "latest_price": 600.4, "short_moving_average": 599.9, "long_moving_average": 598.8, "generated_signal": "HOLD"},
            {"snapshot_timestamp": "2026-07-12T15:00:00+00:00", "latest_price": 601.2, "short_moving_average": 600.5, "long_moving_average": 598.4, "generated_signal": "BUY"},
        ],
    }
    dashboard_app._render_spy_chart_frame(payload, {"generated_signal": "HOLD", "latest_market_data_timestamp": "2026-07-12T15:00:00+00:00"})

    assert fake_st.session_state.get("dashboard_timeframe") == "5D"


def test_alert_acknowledgement_is_session_local(monkeypatch):
    fake_st = _FakeStreamlit(button_return=True)
    fake_st.session_state["dashboard_acknowledged_alerts"] = []
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    payload = {
        "db_connected": True,
        "recent_orders": [{"submitted": 0, "stop_reason": "daily order limit reached", "event_timestamp": "2026-07-12T15:00:00+00:00", "signal": "BUY"}],
    }
    view = {"review_required": False, "latest_stop_reason": "", "latest_safe_error_message": "", "last_run_timestamp": "2026-07-12 11:00:00 AM ET"}

    dashboard_app.render_notification_center(payload, view)

    assert fake_st.session_state.get("dashboard_acknowledged_alerts")


def test_research_downloads_disable_when_no_rows(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_export_payload"] = {
        "activity": [],
        "signals": [],
        "orders": [],
        "health": [],
        "performance": [],
    }
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    dashboard_app.render_research_page()

    download_calls = [call for call in fake_st._calls if call[0] == "download_button"]
    assert download_calls
    assert all(call[5] is True for call in download_calls)


def test_research_page_renders_evaluation_payload(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_research_payload"] = {
        "db_connected": True,
        "latest_research_run": {"research_run_id": "research-1", "completed_at": "2024-01-10T15:00:00+00:00", "benchmark_symbol": "SPY", "market_regime": "strong_bull", "universe_size": 1, "scanner_duration_seconds": 1.0, "eligible_count": 1, "rejected_count": 0, "error_count": 0, "data_source": "synthetic"},
        "recent_research_runs": [],
        "selected_research_run_id": "research-1",
        "selected_research_candidates": [],
        "research_analytics": {
            "total_research_runs": 1,
            "total_candidate_observations": 1,
            "average_candidates_per_run": 1.0,
            "average_overall_score": 80.0,
            "average_confidence": 70.0,
            "score_distribution": [],
            "confidence_distribution": [],
            "candidate_count_by_sector": [],
            "candidate_count_by_regime": [],
            "signal_distribution": [],
            "top_recurring_symbols": [],
            "average_score_by_sector": [],
            "average_confidence_by_sector": [],
            "average_score_by_regime": [],
            "average_confidence_by_regime": [],
        },
        "latest_research_summary": {},
        "evaluation": {
            "db_connected": True,
            "latest_labeling_run": {"latest_attempted_at": "2024-01-10T15:00:00+00:00"},
            "recent_labeled_observations": [
                {
                    "observation_date": "2024-01-02",
                    "symbol": "AAA",
                    "rank": 1,
                    "overall_score": 80.0,
                    "confidence": 70.0,
                    "sector": "Technology",
                    "market_regime": "strong_bull",
                    "forward_1d_return": 0.01,
                    "forward_5d_return": 0.05,
                    "forward_10d_return": 0.10,
                    "forward_20d_return": 0.20,
                    "forward_1d_excess_return": 0.01,
                    "forward_5d_excess_return": 0.05,
                    "forward_10d_excess_return": 0.10,
                    "forward_20d_excess_return": 0.20,
                    "label_status": "complete",
                }
            ],
            "recent_label_failures": [],
            "selected_horizon": "1d",
            "evaluation_analytics": {
                "benchmark_symbol": "SPY",
                "total_observations": 1,
                "labeled_candidates": 1,
                "status_counts": {"pending": 0, "partial": 0, "complete": 1, "unavailable": 0, "data_error": 0},
                "horizons": {"1d": {"sample_size": 1, "average_raw_return": 0.01, "average_benchmark_return": 0.0, "average_excess_return": 0.01, "median_raw_return": 0.01, "median_excess_return": 0.01, "positive_return_rate": 1.0, "positive_excess_return_rate": 1.0}},
                "score_buckets": {"1d": [{"bucket": "below_40", "candidate_count": 0}]},
                "confidence_buckets": {"1d": [{"bucket": "below_40", "candidate_count": 0}]},
                "regime_analysis": {"1d": []},
                "sector_analysis": {"1d": []},
                "signal_analysis": {"1d": []},
                "rank_analysis": {"1d": []},
                "recurring_symbol_analysis": {"1d": []},
                "correlations": {"1d": {"sample_size": 1, "score_vs_forward_return": None, "score_vs_excess_return": None, "confidence_vs_forward_return": None, "confidence_vs_excess_return": None, "rank_vs_forward_return": None, "rank_vs_excess_return": None}},
                "latest_attempted_at": "2024-01-10T15:00:00+00:00",
            },
            "evaluation_config": {"benchmark_symbol": "SPY"},
        },
    }
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    dashboard_app.render_research_page()

    assert any(call[0] == "markdown" and "Strategy Evaluation" in call[1] for call in fake_st._calls)
    assert any(call[0] == "selectbox" and call[1] == "Evaluation horizon" for call in fake_st._calls)
    assert any(call[0] == "dataframe" for call in fake_st._calls)


def test_factor_attribution_page_renders_payload(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_research_payload"] = {
        "factor_attribution": {
            "db_connected": True,
            "selected_horizon": "1d",
            "selected_factor": "overall_score",
            "factor_options": ["overall_score", "confidence"],
            "factor_attribution_analytics": {
                "feature_importance_summary": [{"factor": "overall_score", "predictive_strength_score": 0.5}],
                "strongest_predictive_factors": [{"factor": "overall_score", "predictive_strength_score": 0.5}],
                "weakest_predictive_factors": [{"factor": "confidence", "predictive_strength_score": 0.1}],
                "factor_correlations": [{"factor": "overall_score", "1d_return_correlation": 0.5}],
                "factor_bucket_analysis": {"overall_score": {"1d": [{"bucket": "80_100", "sample_size": 5, "average_excess_return": 0.02}]}},
                "factor_distributions": {"overall_score": {"sample_size": 5, "mean": 80.0}},
                "minimum_sample_warnings": [{"factor": "overall_score", "bucket": "80_100", "sample_size": 2}],
                "top_factor_combinations": {"1d": [{"combination": "score=80_100", "sample_size": 3, "average_excess_return": 0.03}]},
            },
        }
    }
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    dashboard_app.render_factor_attribution_page()

    assert any(call[0] == "markdown" and "FACTOR ATTRIBUTION" in call[1] for call in fake_st._calls)
    assert any(call[0] == "selectbox" and call[1] == "Attribution horizon" for call in fake_st._calls)
    assert any(call[0] == "selectbox" and call[1] == "Factor" for call in fake_st._calls)
    assert any(call[0] == "dataframe" for call in fake_st._calls)


def test_walk_forward_validation_page_renders_payload(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_research_payload"] = {
        "walk_forward": {
            "db_connected": True,
            "total_validation_runs": 1,
            "latest_run": {
                "run_id": "wf-1",
                "total_windows": 2,
                "completed_windows": 1,
                "skipped_windows": 1,
                "horizon": 20,
                "benchmark_symbol": "SPY",
                "window_type": "rolling",
                "duration_seconds": 1.23,
                "scorecard": {"overall_validation_status": "acceptable", "categories": [{"category": "Out-of-sample performance", "status": "acceptable"}]},
                "performance": {},
                "factor_stability_summary": [{"factor": "trend_score", "stability_percentage": 1.0}],
                "regime_robustness": [{"market_regime": "bull", "average_validation_excess_return": 0.02}],
                "performance_decay": {"trend_slope": -0.001, "performance_decay_flag": False},
            },
            "windows": [
                {
                    "window_id": "rolling-20-1",
                    "training_start_date": "2024-01-01",
                    "training_end_date": "2024-03-01",
                    "validation_start_date": "2024-04-01",
                    "validation_end_date": "2024-04-01",
                    "training_observation_count": 12,
                    "validation_observation_count": 4,
                    "training_metrics": {"all_candidates": {"average_excess_return": 0.01, "positive_excess_rate": 0.6, "sharpe_like_ratio": 0.5}},
                    "validation_metrics": {"all_candidates": {"average_excess_return": 0.02, "positive_excess_rate": 0.75, "sharpe_like_ratio": 0.8, "excess_standard_deviation": 0.03, "cumulative_excess_return": 0.02}},
                    "degradation_metrics": {"average_excess_return": {"validation_degradation": 0.01}},
                    "status": "completed",
                    "warnings": [],
                }
            ],
        }
    }
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    dashboard_app.render_walk_forward_validation_page()

    assert any(call[0] == "markdown" and "WALK-FORWARD VALIDATION" in call[1] for call in fake_st._calls)
    assert any(call[0] == "dataframe" for call in fake_st._calls)


def test_portfolio_research_page_renders_payload(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_research_payload"] = {
        "portfolio_research": {
            "db_connected": True,
            "total_runs": 1,
            "latest_run": {
                "run_id": "portfolio-run-1",
                "horizon": 20,
                "weighting_method": "equal_weight",
                "analytics": {
                    "portfolio_count": 2,
                    "completed_portfolio_count": 2,
                    "skipped_portfolio_count": 0,
                    "average_number_of_holdings": 2,
                    "average_cash_weight": 0.1,
                },
                "method_comparison": [{"method": "equal_weight", "average_excess_return": 0.01}],
                "walk_forward": {"windows": [{"window_id": "rolling-20-1", "degradation": -0.01, "status": "completed"}]},
            },
            "snapshots": [
                {
                    "formation_date": "2024-01-05",
                    "research_run_id": "research-1",
                    "holding_count": 2,
                    "invested_weight": 0.9,
                    "cash_weight": 0.1,
                    "portfolio_return": 0.02,
                    "benchmark_return": 0.01,
                    "excess_return": 0.01,
                    "turnover": 0.15,
                    "maximum_position": 0.5,
                    "status": "completed",
                    "warnings": [],
                    "holdings": [{"symbol": "AAA", "weight": 0.5}],
                    "concentration_metrics": {"hhi": 0.5, "largest_sector_weight": 0.6},
                    "sector_contribution": [{"sector": "Tech", "raw_contribution": 0.01}],
                    "symbol_contribution": [{"symbol": "AAA", "raw_contribution": 0.01}],
                }
            ],
        }
    }
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    dashboard_app.render_portfolio_research_page()

    assert any(call[0] == "markdown" and "PORTFOLIO RESEARCH" in call[1] for call in fake_st._calls)
    assert any(call[0] == "dataframe" for call in fake_st._calls)


def test_strategy_laboratory_page_renders_payload(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_research_payload"] = {
        "strategy_lab": {
            "db_connected": True,
            "total_runs": 1,
            "latest_run": {
                "run_id": "strategy-lab-1",
                "horizon": 20,
                "benchmark": "SPY",
                "comparison_mode": "common_snapshots",
                "start_date": "2024-01-01",
                "end_date": "2024-06-30",
                "status": "completed",
                "strategy_ids": ["baseline_scanner", "trend_focused"],
                "summary": {"common_snapshot_count": 4},
                "transaction_cost_configuration": {"slippage_bps": 0.0},
            },
            "results": [
                {
                    "strategy_id": "baseline_scanner",
                    "analytics": {
                        "average_net_excess_return": 0.01,
                        "positive_net_excess_rate": 0.6,
                        "volatility": 0.02,
                        "maximum_drawdown": -0.05,
                        "sharpe_like_ratio": 0.5,
                        "average_turnover": 0.3,
                        "hhi": 0.25,
                        "average_gross_return": 0.02,
                        "average_estimated_transaction_cost": 0.0,
                        "average_net_return": 0.02,
                        "average_gross_excess_return": 0.01,
                    },
                    "scorecard": {"composite_score": 65.0, "overall_status": "acceptable", "categories": [{"category": "sample sufficiency", "status": "acceptable"}]},
                    "walk_forward": {"completed_windows": 2, "windows": [{"window_id": "rolling-20-1", "training_portfolio_excess_return": 0.01, "validation_portfolio_excess_return": 0.005, "degradation": -0.005, "turnover_change": 0.01, "status": "completed"}]},
                    "definition": {"strategy_id": "baseline_scanner", "strategy_name": "Baseline Scanner"},
                    "factor_exposure": {"difference_vs_baseline": {"trend_score_difference": 0.0}},
                    "regime": [{"market_regime": "bull", "portfolio_count": 2, "average_net_excess_return": 0.01}],
                    "warnings": [],
                }
            ],
            "pairwise": [{"strategy_a_id": "baseline_scanner", "strategy_b_id": "trend_focused", "common_snapshot_count": 4, "average_net_excess_return_difference": 0.002, "win_rate_a_over_b": 0.5}],
        }
    }
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    dashboard_app.render_strategy_laboratory_page()

    assert any(call[0] == "markdown" and "STRATEGY LABORATORY" in call[1] for call in fake_st._calls)
    assert any(call[0] == "dataframe" for call in fake_st._calls)


def test_paper_validation_page_renders_payload(monkeypatch):
    fake_st = _FakeStreamlit()
    fake_st.session_state["dashboard_research_payload"] = {
        "paper_validation": {
            "db_connected": True,
            "approvals": [{"approval_id": "a1", "strategy_id": "baseline_scanner", "enabled": True}],
            "latest_run": {
                "run_id": "pv-1",
                "strategy_id": "baseline_scanner",
                "approval_id": "a1",
                "mode": "SIMULATION",
                "dry_run": True,
                "status": "completed",
                "proposed_order_count": 3,
                "submitted_order_count": 0,
                "filled_order_count": 0,
                "failed_order_count": 0,
                "performance": {"total_duration": 0.5},
                "configuration": {},
            },
            "latest_orders": [{"paper_order_id": "o1", "symbol": "AAA", "risk_status": "approved"}],
            "latest_position_snapshots": [{"snapshot_id": "s1", "reconciliation_status": "matched", "positions": {"AAA": {"quantity": 1.0, "weight": 0.1}}, "warnings": []}],
            "history": [{"run_id": "pv-1", "status": "completed"}],
        }
    }
    monkeypatch.setattr(dashboard_app, "st", fake_st)

    dashboard_app.render_paper_validation_page()

    assert any(call[0] == "markdown" and "PAPER VALIDATION" in call[1] for call in fake_st._calls)
    assert any(call[0] == "dataframe" for call in fake_st._calls)


def test_dashboard_app_has_no_use_container_width_calls():
    module_text = (REPO_ROOT / "dashboard_app.py").read_text(encoding="utf-8")
    assert "use_container_width" not in module_text


def test_live_dashboard_header_cannot_inherit_a_paper_trial_label():
    module_text = (REPO_ROOT / "dashboard_app.py").read_text(encoding="utf-8")
    assert 'UI_BUILD_LABEL = "LIVE ACCOUNT" if LIVE_DASHBOARD_PROCESS' in module_text
    assert 'MOBILE_MODE_LABEL = "STOCKS · LIVE ACCOUNT" if LIVE_DASHBOARD_PROCESS' in module_text


