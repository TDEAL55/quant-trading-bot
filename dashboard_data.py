from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from alpaca_paper_broker import AlpacaPaperBroker
from monitoring_db import MonitoringDatabase
from paper_trade_ledger import build_closed_trade_records, summarize_closed_trade_records
from portfolio_entry_policy import evaluate_portfolio_entry_policy, settings_from_environment as portfolio_entry_settings
from dashboard_models import build_dashboard_dataset
from evaluation_data import fetch_evaluation_dashboard_payload
from daily_run_repository import DailyRunRepository
from factor_attribution import fetch_factor_attribution_dashboard_payload
from factor_intelligence_data import fetch_factor_intelligence_dashboard_payload
from performance_dashboard import fetch_performance_dashboard_payload
from performance_comparison import build_performance_comparison, load_performance_artifact
from paper_validation_data import fetch_paper_validation_dashboard_payload
from portfolio_research_data import fetch_portfolio_research_dashboard_payload
from quantum_score_data import fetch_quantum_score_dashboard_payload
from research_data import fetch_research_dashboard_payload
from scanner_data import fetch_scan_rejection_reasons, fetch_scanner_sector_distribution, fetch_top_ranked_stocks
from self_improving_data import fetch_self_improving_dashboard_payload
from stock_pnl_reconstruction import is_bot_stock_order, reconstruct_stock_realized_pnl, realized_events_by_exit_order_id
from strategy_lab_data import fetch_strategy_lab_dashboard_payload
from trade_review import build_trade_review, index_submission_records
from walk_forward_data import fetch_walk_forward_dashboard_payload


def _enabled(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _systemd_service_active(service_name: str) -> bool:
    try:
        result = subprocess.run(
            ["systemctl", "is-active", "--quiet", service_name],
            check=False,
            capture_output=True,
            timeout=2,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def _broker_order_to_dashboard_event(order: dict[str, Any], closed_trade: dict[str, Any] | None = None) -> dict[str, Any]:
    status = str(order.get("status") or "unknown").strip().lower()
    side = str(order.get("side") or "").strip().upper()
    timestamp = str(
        (order.get("filled_at") if status == "filled" else None)
        or (order.get("submitted_at") if status == "filled" else None)
        or order.get("updated_at")
        or order.get("submitted_at")
        or ""
    )
    requested_quantity = abs(float(order.get("requested_quantity") or 0.0))
    filled_quantity = abs(float(order.get("filled_quantity") or 0.0))
    fill_price = float(order.get("average_fill_price") or 0.0)
    event_quantity = filled_quantity if filled_quantity > 0 else requested_quantity
    trade = dict(closed_trade or {})
    return {
        "event_timestamp": timestamp,
        "market_date": timestamp[:10] if len(timestamp) >= 10 else "",
        "symbol": str(order.get("symbol") or "").upper(),
        "asset_class": str(order.get("asset_class") or "").lower(),
        "signal": side,
        "side": side,
        "quantity": requested_quantity,
        "filled_quantity": filled_quantity,
        "average_fill_price": fill_price,
        "notional": event_quantity * fill_price,
        "order_type": str(order.get("order_type") or "market").lower(),
        "time_in_force": str(order.get("time_in_force") or "day").lower(),
        "safe_order_status": status,
        "status": status,
        "submitted": 1,
        "broker_order_id": str(order.get("order_id") or ""),
        "client_order_id": str(order.get("client_order_id") or ""),
        "stop_reason": str(order.get("rejection_reason") or ""),
        "realized_profit_loss": float(trade.get("net_pnl")) if trade.get("net_pnl") is not None else None,
        "realized_return_percentage": float(trade.get("percentage_return")) if trade.get("percentage_return") is not None else None,
        "realized_pl_exact": bool(trade.get("is_exact")) if trade.get("is_exact") is not None else None,
        "realized_pl_source": str(trade.get("source") or ""),
        "closed_trade": bool(trade),
        "source": "alpaca_paper_broker",
    }


def _summarize_bot_closed_orders(orders: list[dict[str, Any]]) -> dict[str, Any]:
    return summarize_closed_trade_records(build_closed_trade_records(orders))


_MANUAL_STOCK_INTERFERENCE_REASON = (
    "manual_stock_fills_were_excluded_so_inventory_interactions_are_not_provable"
)


def _stock_pnl_display_confidence(reconstruction: dict[str, Any]) -> str:
    """Return the strongest safe label for a broker-fill P/L headline.

    A reconstruction can be globally partial because old manual fills touched
    symbols that are unrelated to a fully matched bot round trip.  In that
    narrow case the bot-only subtotal is still confirmed and should not be
    replaced with a misleading zero.  Manual activity in the same symbol, or
    any other completeness problem, remains fail-closed.
    """
    diagnostic = dict(reconstruction or {})
    realized_events = list(diagnostic.get("realized_events") or [])
    closed_count = int(diagnostic.get("closed_trade_count") or 0)
    if (
        diagnostic.get("is_exact")
        and diagnostic.get("confidence") == "exact"
        and closed_count > 0
        and len(realized_events) == closed_count
    ):
        return "exact"

    reasons = {str(reason or "").strip() for reason in diagnostic.get("confidence_reasons") or []}
    interfering_symbols = {
        str(symbol or "").strip().upper()
        for symbol in diagnostic.get("interfering_manual_stock_symbols") or []
        if str(symbol or "").strip()
    }
    realized_symbols = {
        str(event.get("symbol") or "").strip().upper()
        for event in realized_events
        if str(event.get("symbol") or "").strip()
    }
    if (
        diagnostic.get("confidence") == "partial"
        and reasons == {_MANUAL_STOCK_INTERFERENCE_REASON}
        and closed_count > 0
        and len(realized_events) == closed_count
        and realized_symbols
        and realized_symbols.isdisjoint(interfering_symbols)
    ):
        return "confirmed_bot_only"
    return ""


def _fetch_paper_account_snapshot(
    paper_broker_factory=AlpacaPaperBroker,
    *,
    strategy_by_order_id: dict[str, Any] | None = None,
    broker_mode: str = "PAPER",
    snapshot_source: str = "alpaca_paper_read_only",
) -> dict[str, Any]:
    broker = paper_broker_factory(mode=broker_mode)
    account = broker.get_account()
    positions_by_symbol = broker.get_positions()
    open_orders = broker.get_open_orders()
    broker_orders = list(getattr(broker, "get_order_history", lambda limit=50: [])(limit=500) or [])
    closed_records = build_closed_trade_records(broker_orders)
    closed_summary = summarize_closed_trade_records(closed_records)
    stock_pnl_reconstruction = reconstruct_stock_realized_pnl(
        broker_orders,
        bot_orders_only=True,
        history_limit=500,
        strategy_by_order_id=strategy_by_order_id,
    )
    try:
        market_clock = dict(getattr(broker, "get_market_clock", lambda: {})() or {})
    except Exception:
        market_clock = {}
    positions = [
        {
            "symbol": symbol,
            "quantity": details.get("quantity", 0.0),
            "average_entry_price": details.get("avg_price", 0.0),
            "current_price": details.get("current_price", 0.0),
            "market_value": details.get("market_value", 0.0),
            "unrealized_pl": details.get("unrealized_pl", 0.0),
            "unrealized_plpc": details.get("unrealized_plpc", 0.0),
            "asset_class": details.get("asset_class", ""),
        }
        for symbol, details in sorted(positions_by_symbol.items())
    ]
    closed_by_order_id = {
        str(record.get("trade_id") or "").removeprefix("alpaca-").removesuffix("-closed"): record
        for record in closed_records
    }
    reconstructed_stock_by_order_id = realized_events_by_exit_order_id(stock_pnl_reconstruction)
    stock_reconstruction_exact = bool(stock_pnl_reconstruction.get("is_exact"))
    stock_display_confidence = _stock_pnl_display_confidence(stock_pnl_reconstruction)
    stock_reconstruction_displayable = bool(stock_display_confidence)
    interfering_manual_symbols = {
        str(symbol or "").strip().upper()
        for symbol in stock_pnl_reconstruction.get("interfering_manual_stock_symbols") or []
    }

    def _closed_trade_for_order(order: dict[str, Any]) -> dict[str, Any] | None:
        order_id = str(order.get("order_id") or order.get("client_order_id") or "")
        client_order_id = str(order.get("client_order_id") or "")
        reconstructed = reconstructed_stock_by_order_id.get(order_id) or reconstructed_stock_by_order_id.get(client_order_id)
        if is_bot_stock_order(order):
            reconstructed_symbol = str((reconstructed or {}).get("symbol") or "").strip().upper()
            if (
                reconstructed is None
                or not stock_reconstruction_displayable
                or reconstructed_symbol in interfering_manual_symbols
            ):
                return None
            return {
                "net_pnl": reconstructed.get("realized_pnl"),
                "percentage_return": reconstructed.get("percentage_return"),
                "is_exact": True,
                "source": (
                    stock_pnl_reconstruction.get("source")
                    if stock_reconstruction_exact
                    else "alpaca_confirmed_bot_only_filled_stock_orders"
                ),
            }
        return closed_by_order_id.get(order_id)

    recent_orders = sorted(
        (
            _broker_order_to_dashboard_event(order, _closed_trade_for_order(order))
            for order in broker_orders
        ),
        key=lambda event: str(event.get("event_timestamp") or ""),
        reverse=True,
    )[:120]
    if snapshot_source != "alpaca_paper_read_only":
        for event in recent_orders:
            event["source"] = snapshot_source
    equity = float(account.get("equity") or account.get("portfolio_value") or 0.0)
    last_equity = float(account.get("last_equity") or equity)
    exact_stock_closed_count = (
        int(stock_pnl_reconstruction.get("closed_trade_count") or 0)
        if stock_reconstruction_displayable
        else 0
    )
    portfolio_entry_policy = evaluate_portfolio_entry_policy(
        account=account,
        positions=positions_by_symbol,
        settings=portfolio_entry_settings(),
    )
    return {
        "snapshot_timestamp": datetime.now(timezone.utc).isoformat(),
        "account_status": account.get("status", "unknown"),
        "portfolio_value": account.get("portfolio_value", account.get("equity", 0.0)),
        "equity": equity,
        "last_equity": last_equity,
        "account_balance_change": float(account.get("account_balance_change") or equity - last_equity),
        "intraday_adjustments": float(account.get("intraday_adjustments") or 0.0),
        "day_pl": float(account.get("day_pl") if account.get("day_pl") is not None else equity - last_equity),
        "cash": account.get("cash", 0.0),
        "buying_power": account.get("buying_power", 0.0),
        "open_positions": len(positions),
        "unrealized_paper_pl": sum(float(item.get("unrealized_pl") or 0.0) for item in positions),
        "realized_paper_pl": (
            float(stock_pnl_reconstruction.get("realized_stock_pnl") or 0.0)
            if exact_stock_closed_count
            else None
        ),
        "closed_trade_count": exact_stock_closed_count,
        "closed_trade_source": (
            (
                stock_pnl_reconstruction.get("source")
                if stock_display_confidence == "exact"
                else "alpaca_confirmed_bot_only_filled_stock_orders"
            )
            if stock_reconstruction_displayable
            else "broker_stock_reconstruction_incomplete_use_durable_ledger"
        ),
        "pending_orders": len(open_orders),
        "positions": positions,
        "short_positions": sum(1 for item in positions if float(item.get("quantity") or 0.0) < 0),
        "gross_exposure": sum(abs(float(item.get("market_value") or 0.0)) for item in positions),
        "recent_orders": recent_orders,
        "market_clock": market_clock,
        "market_open": market_clock.get("is_open") if "is_open" in market_clock else None,
        "stock_pnl_reconstruction": stock_pnl_reconstruction,
        "portfolio_entry_policy": portfolio_entry_policy,
        "source": snapshot_source,
    }


def build_live_daily_cycle_report(
    live_state: dict[str, Any], *, now: datetime | None = None
) -> dict[str, Any]:
    """Expose recorded Eastern-time cycle outcomes without inferring missing history."""
    observed_now = now or datetime.now(timezone.utc)
    day_key = observed_now.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    daily = dict(live_state.get("daily_cycle_reports") or {})
    row = dict(daily.get(day_key) or {})
    return {
        "date_et": day_key,
        "available": bool(row),
        "first_recorded_at": row.get("first_recorded_at"),
        "last_recorded_at": row.get("last_recorded_at"),
        "last_observed_date_et": max(daily) if daily else None,
        "total_cycles": int(row.get("total_cycles") or 0),
        "counts": dict(row.get("counts") or {}),
        "reason_counts": dict(row.get("reason_counts") or {}),
        "candidate_scans": int(row.get("candidate_scans") or 0),
        "ranked_candidates": int(row.get("ranked_candidates") or 0),
        "evaluated_candidates": int(row.get("evaluated_candidates") or 0),
        "empty_ranked_scans": int(row.get("empty_ranked_scans") or 0),
        "candidate_rejection_counts": dict(row.get("candidate_rejection_counts") or {}),
        "signal_reason_counts": dict(row.get("signal_reason_counts") or {}),
        "correlation_history_causes": dict(row.get("correlation_history_causes") or {}),
        "recent_days": [dict(daily[key]) for key in sorted(daily)[-7:]],
    }


def fetch_live_dashboard_payload(
    *,
    live_broker_factory=None,
    service_probe=_systemd_service_active,
    state_path: str | Path | None = None,
) -> dict[str, Any]:
    """Fetch the live account through a read-only broker adapter only."""
    if live_broker_factory is None:
        from alpaca_live_broker import AlpacaLiveBroker

        live_broker_factory = lambda mode="LIVE": AlpacaLiveBroker(mode=mode, read_only=True)

    live_state_path = Path(state_path or os.getenv("LIVE_STATE_PATH", "/var/lib/quant-bot/live-micro-state.json"))
    try:
        live_state = json.loads(live_state_path.read_text(encoding="utf-8"))
        if not isinstance(live_state, dict):
            live_state = {}
    except (FileNotFoundError, OSError, ValueError, TypeError):
        live_state = {}
    submission_records = list(live_state.get("submissions") or [])
    last_cycle = dict(live_state.get("last_cycle") or {})
    last_scan_summary = dict(last_cycle.get("scan_summary") or {})
    candidate_funnel = dict(last_cycle.get("candidate_funnel") or {})
    live_exit_shadow = list(last_cycle.get("live_exit_shadow") or [])
    live_exit_actions = list(last_cycle.get("live_exit_actions") or [])
    event_risk_reviews = list(last_cycle.get("event_risk_reviews") or [])
    premarket_gap_shadow = list(last_cycle.get("premarket_gap_shadow") or [])
    shadow_exit_trial_summary = dict(last_cycle.get("shadow_exit_trial_summary") or {})
    scanner_rejections = list(candidate_funnel.get("near_misses") or [])
    scanner_rejections.extend(
        {
            "symbol": "SCAN_STAGE",
            "reason": str(reason),
            "count": int(count or 0),
        }
        for reason, count in dict(last_scan_summary.get("filtered_count_by_reason") or {}).items()
    )
    last_cycle_reasons = [str(item) for item in list(last_cycle.get("reasons") or [])]
    last_cycle_reason_text = ", ".join(last_cycle_reasons) or str(last_cycle.get("status") or "waiting")
    strategy_metadata = index_submission_records(submission_records)
    snapshot = _fetch_paper_account_snapshot(
        live_broker_factory,
        strategy_by_order_id=strategy_metadata,
        broker_mode="LIVE",
        snapshot_source="alpaca_live_read_only",
    )
    reconstruction = dict(snapshot.get("stock_pnl_reconstruction") or {})
    trade_review = build_trade_review(
        reconstruction,
        submission_records=submission_records,
        price_paths=dict(live_state.get("price_paths") or {}),
    )
    performance_comparison = build_performance_comparison(
        backtest=load_performance_artifact(
            os.getenv("BACKTEST_PERFORMANCE_PATH", "/var/lib/quant-bot/backtest-performance.json")
        ),
        paper=load_performance_artifact(
            os.getenv("PAPER_PERFORMANCE_PATH", "/var/lib/quant-bot/paper-performance.json")
        ),
        live=trade_review,
    )
    confidence = _stock_pnl_display_confidence(reconstruction)
    closed_count = int(reconstruction.get("closed_trade_count") or 0) if confidence else 0
    realized_pl = float(reconstruction.get("realized_stock_pnl") or 0.0) if confidence else 0.0
    snapshot["realized_paper_pl"] = realized_pl
    snapshot["closed_trade_count"] = closed_count
    snapshot["closed_trade_source"] = "live_broker_filled_stock_orders"
    timestamp = str(snapshot.get("snapshot_timestamp") or datetime.now(timezone.utc).isoformat())
    service_active = bool(service_probe("quant-bot-live-micro.service"))
    starting_equity = float(os.getenv("LIVE_DASHBOARD_STARTING_EQUITY", "0") or 0)
    if starting_equity <= 0:
        starting_equity = float(snapshot.get("equity") or snapshot.get("portfolio_value") or 0.0)
    stock_summary = {
        "closed_trades": closed_count,
        "net_pnl": realized_pl,
        "source": "live_broker_filled_stock_orders",
        "confidence": confidence or "awaiting_complete_live_fills",
    }
    return {
        "db_connected": False,
        "latest_run": {
            "run_timestamp": str(last_cycle.get("recorded_at") or timestamp),
            "trading_mode": "LIVE",
            "bot_status": "healthy" if service_active else "stopped",
            "stop_reason": last_cycle_reason_text,
        },
        "latest_success": {"run_timestamp": str(last_cycle.get("recorded_at") or timestamp), "trading_mode": "LIVE"},
        "latest_signal": {
            "market_open": snapshot.get("market_open"),
            "trade_or_skip_reason": last_cycle_reason_text,
            "snapshot_timestamp": str(last_cycle.get("recorded_at") or timestamp),
        },
        "latest_account": snapshot,
        "starting_account": {
            "portfolio_value": starting_equity,
            "equity": starting_equity,
            "source": "live_dashboard_baseline",
        },
        "recent_runs": [],
        "recent_orders": list(snapshot.get("recent_orders") or []),
        "portfolio_history": [],
        "signal_history": [],
        "order_count_by_day": [],
        "latest_scanner_run": {
            "status": str(last_cycle.get("status") or "waiting"),
            "completed_at": str(last_cycle.get("recorded_at") or ""),
            "symbol_count": int(
                last_scan_summary.get("universe_total_count")
                or last_scan_summary.get("symbol_count")
                or 0
            ),
            "success_count": int(last_scan_summary.get("success_count") or 0),
            "error_count": int(last_scan_summary.get("error_count") or 0),
            "eligible_count": int(
                last_scan_summary.get("eligible_count")
                or (1 if last_cycle.get("candidate_symbol") else 0)
            ),
            "reason": last_cycle_reason_text,
            "candidate_funnel": candidate_funnel,
        },
        "top_scanner_results": [],
        "scanner_rejections": scanner_rejections[:50],
        "scanner_sector_distribution": [],
        "service_health": {
            "recent_error_count_24h": 0,
            "observed_runner_restarts_24h": 0,
            "observed_runner_run_id_transitions": 0,
            "continuous_service_active": service_active,
        },
        "paper_tuning": {
            "closed_trades": dict(stock_summary),
            "closed_trades_by_asset": {
                "stocks": dict(stock_summary),
                "crypto": {"closed_trades": 0, "net_pnl": 0.0},
                "options": {"closed_trades": 0, "net_pnl": 0.0},
            },
            "live_dashboard_mode": True,
        },
        "crypto": {"enabled": False, "positions": [], "recent_orders": []},
        "options": {"enabled": False, "positions": [], "recent_orders": []},
        "stock_pnl_reconstruction": reconstruction,
        "trade_review": trade_review,
        "performance_comparison": performance_comparison,
        "daily_cycle_report": build_live_daily_cycle_report(live_state),
        "live_readiness": dict(last_cycle.get("readiness") or {}),
        "live_exit_shadow": live_exit_shadow,
        "live_exit_actions": live_exit_actions,
        "event_risk_reviews": event_risk_reviews,
        "premarket_gap_shadow": premarket_gap_shadow,
        "shadow_exit_trial_summary": shadow_exit_trial_summary,
        "research": {"db_connected": False},
        "dashboard_data_profile": "live-micro-account",
    }


def _is_crypto_row(row: dict[str, Any]) -> bool:
    symbol = str((row or {}).get("symbol") or "").strip().upper()
    asset_class = str((row or {}).get("asset_class") or "").strip().lower()
    client_order_id = str((row or {}).get("client_order_id") or "").strip().lower()
    return bool(asset_class == "crypto" or "/" in symbol or client_order_id.startswith("qtb-crypto-"))


def _fetch_crypto_dashboard_snapshot(
    latest_account: dict[str, Any],
    recent_orders: list[dict[str, Any]],
    *,
    status_path: str | Path | None = None,
    closed_trade_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    path = Path(status_path or os.getenv("CRYPTO_STATUS_PATH", "/var/lib/quant-bot/crypto-status.json"))
    status: dict[str, Any] = {
        "enabled": _enabled(os.getenv("CRYPTO_TRADING_ENABLED", "false")),
        "market": "24/7",
        "cycle_status": "waiting",
        "updated_at": "",
        "signals": [],
        "last_order": {},
    }
    try:
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                status.update(loaded)
    except (OSError, ValueError, TypeError) as exc:
        status["status_read_error"] = type(exc).__name__

    positions = [dict(row or {}) for row in list((latest_account or {}).get("positions") or []) if _is_crypto_row(dict(row or {}))]
    crypto_orders = [dict(row or {}) for row in list(recent_orders or []) if _is_crypto_row(dict(row or {}))]
    status["positions"] = positions
    status["recent_orders"] = crypto_orders[:20]
    status["open_position_count"] = len(positions)
    status["crypto_exposure"] = sum(abs(float(row.get("market_value") or 0.0)) for row in positions)
    status["unrealized_pl"] = sum(float(row.get("unrealized_pl") or 0.0) for row in positions)
    status["realized_pl"] = float((closed_trade_summary or {}).get("net_pnl") or 0.0)
    status["closed_trade_count"] = int((closed_trade_summary or {}).get("closed_trades") or 0)
    status["status_path"] = str(path)
    return status


def _is_option_row(row: dict[str, Any]) -> bool:
    asset_class = str((row or {}).get("asset_class") or "").strip().lower()
    client_order_id = str((row or {}).get("client_order_id") or "").strip().lower()
    return bool(asset_class in {"us_option", "option"} or client_order_id.startswith("qtb-option-"))


def _fetch_options_dashboard_snapshot(
    latest_account: dict[str, Any],
    recent_orders: list[dict[str, Any]],
    *,
    status_path: str | Path | None = None,
    closed_trade_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    path = Path(status_path or os.getenv("OPTIONS_STATUS_PATH", "/var/lib/quant-bot/options-status.json"))
    status: dict[str, Any] = {
        "enabled": _enabled(os.getenv("OPTIONS_TRADING_ENABLED", "false")),
        "market": "US regular hours",
        "strategy_scope": "long calls and long puts",
        "cycle_status": "waiting",
        "updated_at": "",
        "signals": [],
        "last_order": {},
    }
    try:
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                status.update(loaded)
    except (OSError, ValueError, TypeError) as exc:
        status["status_read_error"] = type(exc).__name__

    positions = [dict(row or {}) for row in list((latest_account or {}).get("positions") or []) if _is_option_row(dict(row or {}))]
    option_orders = [dict(row or {}) for row in list(recent_orders or []) if _is_option_row(dict(row or {}))]
    status["positions"] = positions
    status["recent_orders"] = option_orders[:20]
    status["open_position_count"] = len(positions)
    status["options_exposure"] = sum(abs(float(row.get("market_value") or 0.0)) for row in positions)
    status["unrealized_pl"] = sum(float(row.get("unrealized_pl") or 0.0) for row in positions)
    status["realized_pl"] = float((closed_trade_summary or {}).get("net_pnl") or 0.0)
    status["closed_trade_count"] = int((closed_trade_summary or {}).get("closed_trades") or 0)
    status["status_path"] = str(path)
    return status


def _fetch_paper_tuning_snapshot(db: MonitoringDatabase) -> dict[str, Any]:
    validation = db.query_one(
        """
        SELECT
            COUNT(*) AS validation_runs,
            COALESCE(SUM(proposed_order_count), 0) AS orders_proposed,
            COALESCE(SUM(approved_order_count), 0) AS orders_approved,
            COALESCE(SUM(submitted_order_count), 0) AS orders_submitted,
            COALESCE(SUM(filled_order_count), 0) AS orders_filled,
            COALESCE(SUM(failed_order_count), 0) AS orders_failed,
            COALESCE(SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), 0) AS reconciliation_failures
        FROM paper_validation_runs
        WHERE dry_run = 0
        """
    ) or {}
    closed_trades = db.query_one(
        """
        SELECT
            COUNT(*) AS closed_trades,
            COALESCE(SUM(CASE WHEN net_pnl > 0 THEN 1 ELSE 0 END), 0) AS winning_trades,
            COALESCE(SUM(CASE WHEN net_pnl < 0 THEN 1 ELSE 0 END), 0) AS losing_trades,
            COALESCE(SUM(net_pnl), 0) AS net_pnl,
            COALESCE(AVG(net_pnl), 0) AS expectancy,
            COALESCE(AVG(percentage_return), 0) AS average_return
        FROM strategy_closed_trades
        """
    ) or {}
    closed_trade_rows = db.query_all(
        """
        SELECT
            CASE
                WHEN LOWER(COALESCE(strategy_id, '')) LIKE '%crypto%' THEN 'crypto'
                WHEN LOWER(COALESCE(strategy_id, '')) LIKE '%option%' THEN 'options'
                ELSE 'stocks'
            END AS asset_group,
            COUNT(*) AS closed_trades,
            COALESCE(SUM(net_pnl), 0) AS net_pnl
        FROM strategy_closed_trades
        GROUP BY asset_group
        """
    ) or []
    closed_trades_by_asset = {
        "stocks": {"closed_trades": 0, "net_pnl": 0.0},
        "crypto": {"closed_trades": 0, "net_pnl": 0.0},
        "options": {"closed_trades": 0, "net_pnl": 0.0},
    }
    for row in closed_trade_rows:
        asset_group = str((row or {}).get("asset_group") or "").strip().lower()
        if asset_group in closed_trades_by_asset:
            closed_trades_by_asset[asset_group] = {
                "closed_trades": int((row or {}).get("closed_trades") or 0),
                "net_pnl": float((row or {}).get("net_pnl") or 0.0),
            }
    order_statuses = db.query_all(
        """
        SELECT LOWER(submission_status) AS status, COUNT(*) AS count
        FROM paper_orders
        GROUP BY LOWER(submission_status)
        ORDER BY count DESC, status ASC
        """
    )
    notification_statuses = db.query_all(
        """
        SELECT delivery_status AS status, COUNT(*) AS count
        FROM notification_history
        GROUP BY delivery_status
        ORDER BY count DESC, delivery_status ASC
        """
    )
    latest_notification = db.query_one(
        """
        SELECT timestamp, provider, delivery_status, retry_count, safe_error_message
        FROM notification_history
        ORDER BY timestamp DESC
        LIMIT 1
        """
    ) or {}
    latest_position_reviews = db.fetch_latest_position_reviews(limit=25)
    return {
        "validation": dict(validation),
        "closed_trades": dict(closed_trades),
        "closed_trades_by_asset": closed_trades_by_asset,
        "order_statuses": list(order_statuses or []),
        "notification_statuses": list(notification_statuses or []),
        "latest_notification": dict(latest_notification),
        "latest_position_reviews": list(latest_position_reviews or []),
    }


def _attach_recorded_closed_trade_pl(
    latest_account: dict[str, Any],
    paper_tuning: dict[str, Any],
) -> dict[str, Any]:
    account = dict(latest_account or {})
    closed = dict((paper_tuning or {}).get("closed_trades") or {})
    recorded_count = int(closed.get("closed_trades") or 0)
    # The durable ledger is the all-time source of truth. The broker-order
    # reconstruction is deliberately limited to recent orders and is only a
    # fallback while the ledger is still empty.
    if recorded_count > 0:
        account["closed_trade_count"] = recorded_count
        account["closed_trade_source"] = "strategy_closed_trades"
        account["realized_paper_pl"] = float(closed.get("net_pnl") or 0.0)
    return account


def _fetch_stock_order_strategy_metadata(db: MonitoringDatabase) -> dict[str, dict[str, Any]]:
    """Read strategy attribution for broker orders without changing persistence."""
    try:
        rows = db.query_all(
            """
            SELECT
                o.broker_order_id,
                o.client_order_id,
                r.strategy_id,
                r.strategy_version
            FROM paper_orders o
            JOIN paper_validation_runs r ON r.run_id = o.run_id
            WHERE COALESCE(o.broker_order_id, o.client_order_id, '') <> ''
            ORDER BY COALESCE(o.filled_at, o.broker_updated_at, o.updated_at, o.created_at) DESC
            LIMIT 5000
            """
        ) or []
    except Exception:
        return {}
    metadata: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = {
            "strategy_id": str((row or {}).get("strategy_id") or "").strip(),
            "strategy_version": str((row or {}).get("strategy_version") or "").strip(),
        }
        for key in ("broker_order_id", "client_order_id"):
            order_id = str((row or {}).get(key) or "").strip()
            if order_id:
                metadata[order_id] = item
    return metadata


def _apply_exact_stock_pnl_reconstruction(
    paper_tuning: dict[str, Any],
    reconstruction: dict[str, Any],
) -> dict[str, Any]:
    """Prefer a proven broker-fill stock total in memory; never mutate the DB."""
    tuning = dict(paper_tuning or {})
    diagnostic = dict(reconstruction or {})
    realized_events = list(diagnostic.get("realized_events") or [])
    credible = bool(
        diagnostic.get("is_exact")
        and diagnostic.get("confidence") == "exact"
        and int(diagnostic.get("closed_trade_count") or 0) > 0
        and int(diagnostic.get("valid_stock_fill_count") or 0) > 0
        and len(realized_events) == int(diagnostic.get("closed_trade_count") or 0)
    )
    tuning["stock_pnl_reconstruction_used"] = credible
    tuning["stock_pnl_reconstruction_confidence"] = str(diagnostic.get("confidence") or "unavailable")
    if not credible:
        return tuning

    by_asset = {
        key: dict(value or {})
        for key, value in dict(tuning.get("closed_trades_by_asset") or {}).items()
    }
    by_asset.setdefault("crypto", {"closed_trades": 0, "net_pnl": 0.0})
    by_asset.setdefault("options", {"closed_trades": 0, "net_pnl": 0.0})
    by_asset["stocks"] = {
        "closed_trades": int(diagnostic.get("closed_trade_count") or 0),
        "net_pnl": float(diagnostic.get("realized_stock_pnl") or 0.0),
        "source": str(diagnostic.get("source") or "alpaca_actual_filled_stock_orders"),
        "confidence": "exact",
        "read_only_reconstruction": True,
    }
    tuning["closed_trades_by_asset"] = by_asset
    return tuning


def fetch_dashboard_payload(
    database_url: str | None,
    database_factory=MonitoringDatabase,
    paper_broker_factory=AlpacaPaperBroker,
    service_probe=_systemd_service_active,
) -> dict[str, Any]:
    db = database_factory(database_url=database_url)
    try:
        research_payload = fetch_research_dashboard_payload(database_url, database_factory=MonitoringDatabase)
        evaluation_payload = fetch_evaluation_dashboard_payload(database_url, database_factory=MonitoringDatabase)
        factor_attribution_payload = fetch_factor_attribution_dashboard_payload(database_url, database_factory=MonitoringDatabase)
        factor_intelligence_payload = fetch_factor_intelligence_dashboard_payload(database_url)
        walk_forward_payload = fetch_walk_forward_dashboard_payload(database_url)
        portfolio_research_payload = fetch_portfolio_research_dashboard_payload(database_url)
        strategy_lab_payload = fetch_strategy_lab_dashboard_payload(database_url)
        paper_validation_payload = fetch_paper_validation_dashboard_payload(database_url)
        performance_payload = fetch_performance_dashboard_payload(database_url)
        quantum_payload = fetch_quantum_score_dashboard_payload(database_url)
        self_improving_payload = fetch_self_improving_dashboard_payload(database_url)
        daily_run_repo = DailyRunRepository(database_url=database_url)
        try:
            daily_run_payload = daily_run_repo.dashboard_payload()
        finally:
            daily_run_repo.close()
        research_payload["evaluation"] = evaluation_payload
        research_payload["factor_attribution"] = factor_attribution_payload
        research_payload["factor_intelligence"] = factor_intelligence_payload
        research_payload["walk_forward"] = walk_forward_payload
        research_payload["portfolio_research"] = portfolio_research_payload
        research_payload["strategy_lab"] = strategy_lab_payload
        research_payload["paper_validation"] = paper_validation_payload
        research_payload["performance_intelligence"] = performance_payload
        research_payload["quantum_score"] = quantum_payload
        research_payload["self_improving"] = self_improving_payload
        research_payload["daily_runs"] = daily_run_payload
    except Exception:
        research_payload = {
            "db_connected": False,
            "latest_research_run": {},
            "recent_research_runs": [],
            "selected_research_run_id": "",
            "selected_research_candidates": [],
            "research_analytics": {
                "total_research_runs": 0,
                "total_candidate_observations": 0,
                "average_candidates_per_run": 0.0,
                "average_overall_score": 0.0,
                "average_confidence": 0.0,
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
                "db_connected": False,
                "latest_labeling_run": {},
                "recent_labeled_observations": [],
                "recent_label_failures": [],
                "selected_horizon": "20d",
                "evaluation_analytics": {
                    "benchmark_symbol": "SPY",
                    "total_observations": 0,
                    "labeled_candidates": 0,
                    "status_counts": {"pending": 0, "partial": 0, "complete": 0, "unavailable": 0, "data_error": 0},
                    "horizons": {},
                    "score_buckets": {},
                    "confidence_buckets": {},
                    "regime_analysis": {},
                    "sector_analysis": {},
                    "signal_analysis": {},
                    "rank_analysis": {},
                    "recurring_symbol_analysis": {},
                    "correlations": {},
                    "latest_attempted_at": None,
                },
                "evaluation_config": {},
            },
            "factor_attribution": {
                "db_connected": False,
                "selected_horizon": "20d",
                "selected_factor": "overall_score",
                "factor_attribution_analytics": {
                    "factor_bucket_analysis": {},
                    "factor_distributions": {},
                    "factor_correlations": [],
                    "feature_importance_summary": [],
                    "strongest_predictive_factors": [],
                    "weakest_predictive_factors": [],
                    "minimum_sample_warnings": [],
                    "top_factor_combinations": {},
                },
                "factor_options": [],
            },
            "factor_intelligence": {
                "db_connected": False,
                "latest_run": {},
                "leaderboard": [],
                "predictive": [],
                "bucket": [],
                "stability": [],
                "regime": [],
                "redundancy": [],
                "warnings": [],
                "research_note": "Historical research analytics only. No automatic strategy-weight updates.",
            },
            "walk_forward": {
                "db_connected": False,
                "total_validation_runs": 0,
                "latest_run": {},
                "windows": [],
            },
            "portfolio_research": {
                "db_connected": False,
                "total_runs": 0,
                "latest_run": {},
                "snapshots": [],
            },
            "strategy_lab": {
                "db_connected": False,
                "total_runs": 0,
                "latest_run": {},
                "results": [],
                "pairwise": [],
            },
            "paper_validation": {
                "db_connected": False,
                "approvals": [],
                "latest_run": {},
                "latest_orders": [],
                "latest_position_snapshots": [],
                "history": [],
            },
            "performance_intelligence": {
                "db_connected": False,
                "latest_run": {},
                "daily_equity": [],
                "trade_statistics": [],
                "portfolio_snapshots": [],
                "metrics": [],
                "metrics_map": {},
                "daily_report": {},
                "weekly_summary": [],
                "monthly_summary": [],
            },
            "quantum_score": {
                "db_connected": False,
                "latest_run": {},
                "top_candidates": [],
                "selected_candidate": {},
                "candidate_details": {},
            },
            "self_improving": {
                "db_connected": False,
                "trade_memory": [],
                "strategy_leaderboard": [],
                "latest_regime": {},
                "strategy_regime_matrix": [],
                "factor_effectiveness": [],
                "allocation_recommendations": [],
                "strategy_state_recommendations": [],
                "weight_change_recommendations": [],
                "daily_report": {},
                "weekly_report": {},
                "portfolio_intelligence": {
                    "run": {},
                    "recommendations": [],
                    "exposures": [],
                    "reports": [],
                },
            },
            "daily_runs": {
                "db_connected": False,
                "latest_run": {},
                "history": [],
            },
        }
    payload = {
        "db_connected": db.enabled,
        "latest_run": {},
        "latest_success": {},
        "latest_signal": {},
        "latest_account": {},
        "starting_account": {},
        "recent_runs": [],
        "recent_orders": [],
        "portfolio_history": [],
        "signal_history": [],
        "order_count_by_day": [],
        "latest_scanner_run": {},
        "top_scanner_results": [],
        "scanner_rejections": [],
        "scanner_sector_distribution": [],
        "service_health": {},
        "paper_tuning": {},
        "crypto": {},
        "options": {},
        "stock_pnl_reconstruction": {},
        "trade_review": {},
        "research": research_payload,
        "dashboard_data_profile": str(os.getenv("DASHBOARD_DATA_PROFILE", "unspecified")).strip() or "unspecified",
    }
    if not db.enabled:
        return payload
    db.ensure_schema()
    payload["latest_run"] = db.fetch_latest_bot_run() or {}
    payload["latest_success"] = db.fetch_latest_successful_run() or {}
    payload["latest_signal"] = db.fetch_latest_signal_snapshot() or {}
    database_account = db.fetch_latest_account_snapshot() or {}
    fetch_first_account = getattr(db, "fetch_first_account_snapshot", None)
    payload["starting_account"] = fetch_first_account() if callable(fetch_first_account) else {}
    payload["starting_account"] = payload["starting_account"] or {}
    database_orders = db.fetch_recent_order_events(limit=120)
    payload["latest_account"] = database_account
    payload["recent_orders"] = database_orders
    paper_micro_dashboard_mode = _enabled(os.getenv("PAPER_MICRO_DASHBOARD_MODE", "false"))
    if (
        _enabled(os.getenv("DASHBOARD_BROKER_ACCOUNT_FALLBACK_ENABLED", "true"))
        and str(os.getenv("TRADING_MODE", "PAPER")).strip().upper() == "PAPER"
    ):
        try:
            selected_broker_factory = paper_broker_factory
            if paper_micro_dashboard_mode and paper_broker_factory is AlpacaPaperBroker:
                from alpaca_micro_paper_broker import AlpacaMicroPaperBroker

                selected_broker_factory = lambda mode="PAPER": AlpacaMicroPaperBroker(read_only=True)
            broker_snapshot = _fetch_paper_account_snapshot(
                selected_broker_factory,
                strategy_by_order_id=_fetch_stock_order_strategy_metadata(db),
            )
            payload["latest_account"] = broker_snapshot
            payload["recent_orders"] = list(broker_snapshot.get("recent_orders") or [])
            payload["stock_pnl_reconstruction"] = dict(broker_snapshot.get("stock_pnl_reconstruction") or {})
        except Exception as exc:
            payload["broker_sync_error"] = type(exc).__name__
    payload["recent_runs"] = db.fetch_recent_runs(limit=80)
    payload["portfolio_history"] = list(reversed(db.fetch_portfolio_history(limit=500)))
    if not payload["starting_account"] and payload["portfolio_history"]:
        payload["starting_account"] = dict(payload["portfolio_history"][0])
    payload["signal_history"] = list(reversed(db.fetch_signal_history(limit=500)))
    payload["order_count_by_day"] = list(reversed(db.fetch_order_count_by_day(limit=90)))
    payload["latest_scanner_run"] = db.fetch_latest_scanner_run() or {}
    payload["top_scanner_results"] = fetch_top_ranked_stocks(database_url, limit=20, database_factory=MonitoringDatabase)
    payload["scanner_rejections"] = fetch_scan_rejection_reasons(database_url, limit=50, database_factory=MonitoringDatabase)
    payload["scanner_sector_distribution"] = fetch_scanner_sector_distribution(database_url, database_factory=MonitoringDatabase)
    payload["paper_tuning"] = _fetch_paper_tuning_snapshot(db)
    payload["paper_tuning"] = _apply_exact_stock_pnl_reconstruction(
        payload["paper_tuning"],
        payload["stock_pnl_reconstruction"],
    )
    payload["trade_review"] = build_trade_review(payload["stock_pnl_reconstruction"])
    if paper_micro_dashboard_mode:
        reconstruction = dict(payload.get("stock_pnl_reconstruction") or {})
        display_confidence = _stock_pnl_display_confidence(reconstruction)
        displayable = bool(display_confidence)
        closed_count = int(reconstruction.get("closed_trade_count") or 0) if displayable else 0
        realized_pl = float(reconstruction.get("realized_stock_pnl") or 0.0) if displayable else 0.0
        stock_summary = {
            "closed_trades": closed_count,
            "net_pnl": realized_pl,
            "source": "micro_paper_broker_history",
            "confidence": display_confidence or "awaiting_complete_broker_fills",
        }
        payload["paper_tuning"] = {
            "closed_trades": dict(stock_summary),
            "closed_trades_by_asset": {
                "stocks": dict(stock_summary),
                "crypto": {"closed_trades": 0, "net_pnl": 0.0},
                "options": {"closed_trades": 0, "net_pnl": 0.0},
            },
            "paper_micro_dashboard_mode": True,
        }
        payload["latest_account"]["realized_paper_pl"] = realized_pl
        payload["latest_account"]["closed_trade_count"] = closed_count
        payload["latest_account"]["closed_trade_source"] = "micro_paper_broker_history"
        starting_equity = float(os.getenv("PAPER_MICRO_STARTING_EQUITY", "300"))
        payload["starting_account"] = {
            "portfolio_value": starting_equity,
            "equity": starting_equity,
            "source": "paper_micro_trial_baseline",
        }
        payload["portfolio_history"] = []
        account_timestamp = str(payload["latest_account"].get("snapshot_timestamp") or "")
        payload["latest_run"] = {
            "run_timestamp": account_timestamp,
            "trading_mode": "PAPER",
            "stop_reason": "Controlled $300 paper live-mirror trial",
        }
        payload["latest_success"] = dict(payload["latest_run"])
        payload["latest_signal"] = {}
        payload["recent_runs"] = []
        payload["signal_history"] = []
        payload["order_count_by_day"] = []
        payload["latest_scanner_run"] = {}
        payload["top_scanner_results"] = []
        payload["scanner_rejections"] = []
        payload["scanner_sector_distribution"] = []
    payload["latest_account"] = _attach_recorded_closed_trade_pl(
        payload["latest_account"],
        payload["paper_tuning"],
    )
    closed_by_asset = dict(payload["paper_tuning"].get("closed_trades_by_asset") or {})
    payload["crypto"] = _fetch_crypto_dashboard_snapshot(
        payload["latest_account"],
        payload["recent_orders"],
        closed_trade_summary=dict(closed_by_asset.get("crypto") or {}),
    )
    payload["options"] = _fetch_options_dashboard_snapshot(
        payload["latest_account"],
        payload["recent_orders"],
        closed_trade_summary=dict(closed_by_asset.get("options") or {}),
    )

    recent_runs = payload["recent_runs"] or []
    observed_restarts = 0
    previous_run_id = None
    for row in recent_runs:
        run_id = str((row or {}).get("run_id") or "").strip()
        if not run_id:
            continue
        if previous_run_id is not None and run_id != previous_run_id:
            observed_restarts += 1
        previous_run_id = run_id
    recent_error_count_row = db.query_one(
        """
        SELECT COUNT(*) AS error_count
        FROM bot_runs
        WHERE bot_status = ?
          AND run_timestamp >= datetime('now', '-24 hours')
        """,
        ("error",),
    )
    payload["service_health"] = {
        "recent_error_count_24h": int((recent_error_count_row or {}).get("error_count") or 0),
        "observed_runner_restarts_24h": int(observed_restarts),
        "observed_runner_run_id_transitions": int(observed_restarts),
        "continuous_service_active": bool(
            service_probe(
                "quant-bot-paper-micro.service"
                if paper_micro_dashboard_mode
                else "quant-bot-continuous.service"
            )
        ),
    }

    dataset = build_dashboard_dataset(payload)
    return {
        "db_connected": dataset.db_connected,
        "latest_run": dataset.latest_run,
        "latest_success": dataset.latest_success,
        "latest_signal": dataset.latest_signal,
        "latest_account": dataset.latest_account,
        "recent_runs": dataset.recent_runs,
        "recent_orders": dataset.recent_orders,
        "portfolio_history": dataset.portfolio_history,
        "signal_history": dataset.signal_history,
        "order_count_by_day": dataset.order_count_by_day,
        "latest_scanner_run": payload["latest_scanner_run"],
        "top_scanner_results": payload["top_scanner_results"],
        "scanner_rejections": payload["scanner_rejections"],
        "scanner_sector_distribution": payload["scanner_sector_distribution"],
        "service_health": payload["service_health"],
        "paper_tuning": payload["paper_tuning"],
        "crypto": payload["crypto"],
        "options": payload["options"],
        "stock_pnl_reconstruction": payload["stock_pnl_reconstruction"],
        "trade_review": payload["trade_review"],
        "research": payload["research"],
        "starting_account": payload["starting_account"],
        "dashboard_data_profile": payload["dashboard_data_profile"],
        "broker_sync_error": payload.get("broker_sync_error", ""),
    }


