import os
import json
import re
import html
from datetime import datetime, timedelta, time, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

try:
    import streamlit as st
except Exception:  # pragma: no cover
    st = None

try:
    import plotly.express as px
except Exception:  # pragma: no cover
    px = None

try:
    import plotly.graph_objects as go
except Exception:  # pragma: no cover
    go = None

try:
    from streamlit_autorefresh import st_autorefresh
except Exception:  # pragma: no cover
    st_autorefresh = None

from config import (
    BENCHMARK_SYMBOL,
    PAPER_TUNING_PROFILE_ENABLED,
    PORTFOLIO_MAX_POSITION_PERCENT,
    PORTFOLIO_UNKNOWN_SECTOR_MAX_PERCENT,
)
from deployment_config import load_deployment_config
from monitoring_db import MonitoringDatabase
from dashboard_data import fetch_dashboard_payload
from dashboard_exports import export_daily_activity, export_performance_summary, export_sanitized_orders, export_signal_history, export_system_health
from dashboard_charts import build_line_chart, build_market_chart
from dashboard_components import build_palette, status_style
from dashboard_models import build_normalized_view_model
from dashboard_sanitization import sanitize_identifier, sanitize_text
from dashboard_status import classify_market_clock, format_est
from logger_setup import logger
from live_readiness import load_live_readiness_report
from evaluation_data import fetch_evaluation_dashboard_payload
from factor_attribution import fetch_factor_attribution_dashboard_payload
from factor_intelligence_data import fetch_factor_intelligence_dashboard_payload
from paper_validation_data import fetch_paper_validation_dashboard_payload
from pnl_risk_policy import evaluate_account_pnl_policy, settings_from_environment
from portfolio_research_data import fetch_portfolio_research_dashboard_payload
from research_data import fetch_research_dashboard_payload
from strategy_lab_data import fetch_strategy_lab_dashboard_payload
from walk_forward_data import fetch_walk_forward_dashboard_payload


MAX_DAILY_ORDERS = 3
MAX_DAILY_SUBMITTED_NOTIONAL = 30.0
DASHBOARD_VERSION = "v5.0"
LIVE_DASHBOARD_PROCESS = str(os.getenv("LIVE_DASHBOARD_MODE", "false")).strip().lower() in {"1", "true", "yes", "on"}
UI_BUILD_LABEL = "LIVE ACCOUNT" if LIVE_DASHBOARD_PROCESS else os.getenv("DASHBOARD_UI_BUILD_LABEL", "PAPER TRADING DESK")
MOBILE_MODE_LABEL = "STOCKS · LIVE ACCOUNT" if LIVE_DASHBOARD_PROCESS else os.getenv("DASHBOARD_MOBILE_SUBTITLE", "STOCKS · PAPER MODE")
MOBILE_DESKTOP_URL = os.getenv("DASHBOARD_MOBILE_DESKTOP_URL", "/")
EASTERN_TZ = ZoneInfo("America/New_York")
CENTRAL_TZ = ZoneInfo("America/Chicago")
MARKET_OPEN_ET = time(9, 30)
MARKET_CLOSE_ET = time(16, 0)

STATUS_COLORS = {
    "healthy": "#b6f542",
    "warning": "#ffca58",
    "error": "#ff5d73",
    "neutral": "#a9b0bb",
    "buy": "#b6f542",
    "hold": "#a9b0bb",
    "sell": "#ff5d73",
}

THEMES = {
    "Aurora": {
        "bg": "radial-gradient(circle at 8% 0%, #241345 0%, #0e1020 36%, #080a12 100%)",
        "panel": "linear-gradient(140deg, rgba(29, 28, 54, 0.92), rgba(14, 17, 31, 0.88))",
        "text": "#f7f4ff",
        "subtle": "#b8bad0",
        "accent": "#9a7dff",
        "grid": "rgba(154, 125, 255, 0.11)",
    },
    "Midnight Blue": {
        "bg": "radial-gradient(circle at 10% 10%, #1a1e2e 0%, #0e1119 48%, #090c13 100%)",
        "panel": "linear-gradient(130deg, rgba(22, 28, 42, 0.78), rgba(15, 21, 34, 0.66))",
        "text": "#e8eefc",
        "subtle": "#a8b4ca",
        "accent": "#44a3ff",
        "grid": "rgba(68, 163, 255, 0.10)",
    },
    "Black Terminal": {
        "bg": "radial-gradient(circle at 20% 0%, #121212 0%, #080808 58%, #040404 100%)",
        "panel": "linear-gradient(130deg, rgba(14, 14, 14, 0.84), rgba(8, 8, 8, 0.74))",
        "text": "#e8f0e8",
        "subtle": "#9ab29a",
        "accent": "#2ecb70",
        "grid": "rgba(46, 203, 112, 0.10)",
    },
    "Arctic Glass": {
        "bg": "radial-gradient(circle at 12% 8%, #edf5ff 0%, #d7e5f7 52%, #c8d9ee 100%)",
        "panel": "linear-gradient(140deg, rgba(255, 255, 255, 0.76), rgba(229, 240, 255, 0.58))",
        "text": "#13263d",
        "subtle": "#445d78",
        "accent": "#2e7ccf",
        "grid": "rgba(46, 124, 207, 0.10)",
    },
}

PRIMARY_PAGE_OPTIONS = ["Overview", "Portfolio", "Orders", "Strategy", "Performance"]
PAGE_OPTIONS = ["Overview", "Portfolio", "Orders", "Risk", "Operations", "Strategy", "Performance", "Alerts", "Research", "LIVE Readiness", "Factor Attribution", "Factor Intelligence", "Self-Improving", "Walk-Forward Validation", "Portfolio Research", "Strategy Laboratory", "Paper Validation", "Daily Run"]
NAVIGATION_SCOPE_OPTIONS = ["Essentials", "All pages"]
MODE_OPTIONS = ["Standard Mode", "Focus Mode", "Presentation Mode"]
THEME_OPTIONS = ["Ocean Blue"]
AUTO_REFRESH_OPTIONS = ["Off", "30 seconds", "60 seconds", "5 minutes"]
TIMEFRAME_OPTIONS = ["1D", "5D", "1M", "3M"]


def initialize_dashboard_session_state() -> None:
    defaults = {
        "dashboard_authenticated": False,
        "dashboard_page": "Overview",
        "dashboard_page_selector": "Overview",
        "dashboard_navigation_scope": "Essentials",
        "dashboard_navigation_scope_selector": "Essentials",
        "dashboard_theme": "Ocean Blue",
        "dashboard_theme_selector": "Ocean Blue",
        "dashboard_mode": "Standard Mode",
        "dashboard_mode_selector": "Standard Mode",
        "dashboard_focus_mode": False,
        "dashboard_presentation_mode": False,
        "dashboard_timeframe": "1D",
        "dashboard_timeframe_selector": "1D",
        "dashboard_alert_severity": "All",
        "dashboard_acknowledged_alerts": [],
        "dashboard_auto_refresh": "30 seconds",
        "dashboard_auto_refresh_selector": "30 seconds",
        "dashboard_last_manual_refresh_status": "",
        "dashboard_last_refresh": None,
        "dashboard_last_db_refresh": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _refresh_mode_flags() -> None:
    mode = st.session_state.get("dashboard_mode", "Standard Mode")
    st.session_state["dashboard_focus_mode"] = mode == "Focus Mode"
    st.session_state["dashboard_presentation_mode"] = mode == "Presentation Mode"


def _theme_palette(theme_name: str):
    return THEMES.get(theme_name, THEMES["Aurora"])


def _is_market_day(dt_et: datetime) -> bool:
    return dt_et.weekday() < 5


def _next_market_open(dt_et: datetime) -> datetime:
    candidate = dt_et
    if _is_market_day(candidate) and candidate.time() < MARKET_OPEN_ET:
        return candidate.replace(hour=MARKET_OPEN_ET.hour, minute=MARKET_OPEN_ET.minute, second=0, microsecond=0)

    candidate = candidate + timedelta(days=1)
    while not _is_market_day(candidate):
        candidate += timedelta(days=1)
    return candidate.replace(hour=MARKET_OPEN_ET.hour, minute=MARKET_OPEN_ET.minute, second=0, microsecond=0)


def _next_market_close(dt_et: datetime) -> datetime:
    return dt_et.replace(hour=MARKET_CLOSE_ET.hour, minute=MARKET_CLOSE_ET.minute, second=0, microsecond=0)


def format_countdown(delta: timedelta) -> str:
    seconds = max(int(delta.total_seconds()), 0)
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def build_market_clock(now_et: datetime | None = None) -> dict[str, Any]:
    clock = classify_market_clock(now_et)
    return {
        "label": clock.get("label", "MARKET CLOSED"),
        "style": "healthy" if clock.get("is_open") else "neutral",
        "is_open": bool(clock.get("is_open")),
        "countdown_label": clock.get("countdown_label", "Opens in"),
        "countdown": clock.get("countdown_text", "00:00:00"),
        "time_text": clock.get("timestamp", format_timestamp_eastern(now_et)),
    }


def _parse_iso(value) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        normalized = text.replace("Z", "+00:00")
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _timeframe_window(timeframe: str) -> timedelta:
    if timeframe == "1D":
        return timedelta(days=1)
    if timeframe == "5D":
        return timedelta(days=5)
    if timeframe == "1M":
        return timedelta(days=31)
    return timedelta(days=93)


def _bucket_seconds(timeframe: str) -> int:
    if timeframe == "1D":
        return 5 * 60
    if timeframe == "5D":
        return 30 * 60
    if timeframe == "1M":
        return 2 * 60 * 60
    return 4 * 60 * 60


def build_price_points(signal_history, timeframe="1D"):
    points = []
    for row in signal_history or []:
        price = row.get("latest_price")
        ts = _parse_iso(row.get("snapshot_timestamp"))
        if ts is None:
            continue
        price_number = _as_float(price, None)
        if price_number is None:
            continue
        points.append(
            {
                "timestamp": ts,
                "price": price_number,
                "short_ma": _as_float(row.get("short_moving_average"), None),
                "long_ma": _as_float(row.get("long_moving_average"), None),
                "signal": normalize_signal(row.get("generated_signal", "HOLD")),
            }
        )

    if not points:
        return []

    points.sort(key=lambda x: x["timestamp"])
    end_time = points[-1]["timestamp"]
    window = _timeframe_window(timeframe)
    start_time = end_time - window
    filtered = [item for item in points if item["timestamp"] >= start_time]
    return filtered if filtered else points


def build_ohlc_series(price_points, timeframe="1D"):
    if not price_points:
        return []
    bucket_seconds = _bucket_seconds(timeframe)
    buckets = {}
    for point in price_points:
        ts = point["timestamp"]
        epoch = int(ts.timestamp())
        bucket_epoch = epoch - (epoch % bucket_seconds)
        bucket = buckets.setdefault(
            bucket_epoch,
            {
                "timestamp": datetime.fromtimestamp(bucket_epoch, tz=timezone.utc),
                "open": point["price"],
                "high": point["price"],
                "low": point["price"],
                "close": point["price"],
                "short_ma": point.get("short_ma"),
                "long_ma": point.get("long_ma"),
            },
        )
        bucket["high"] = max(bucket["high"], point["price"])
        bucket["low"] = min(bucket["low"], point["price"])
        bucket["close"] = point["price"]
        if point.get("short_ma") is not None:
            bucket["short_ma"] = point["short_ma"]
        if point.get("long_ma") is not None:
            bucket["long_ma"] = point["long_ma"]

    candles = [buckets[key] for key in sorted(buckets.keys())]
    for candle in candles:
        candle["timestamp"] = candle["timestamp"].astimezone(CENTRAL_TZ)
    return candles


def build_signal_strength(ma_distance_value):
    distance = abs(_as_float(ma_distance_value, 0.0))
    max_distance = 2.0
    strength = min(distance / max_distance, 1.0)
    return {
        "value": strength,
        "percent": int(round(strength * 100)),
        "description": "Informational only - based on moving-average separation",
    }


if st is not None and hasattr(st, "cache_data"):

    @st.cache_data(ttl=20, show_spinner=False)
    def _cached_payload(database_url: str | None):
        return _fetch_payload_uncached(database_url)

else:

    def _cached_payload(database_url: str | None):
        return _fetch_payload_uncached(database_url)


def enforce_dashboard_mode(mode: str | None, *, live_dashboard_mode: bool = False):
    normalized = str(mode or "").strip().upper()
    if normalized == "LIVE" and not live_dashboard_mode:
        raise RuntimeError("Dashboard is blocked in LIVE mode")
    if normalized == "LIVE":
        return
    if normalized and normalized != "PAPER":
        raise RuntimeError("Dashboard requires TRADING_MODE=PAPER")


def enforce_paper_mode(mode: str | None):
    """Backward-compatible guard used by the PAPER dashboard tests."""
    enforce_dashboard_mode(mode, live_dashboard_mode=False)


def check_dashboard_password(provided: str, expected: str | None) -> bool:
    if not expected:
        return False
    return str(provided or "") == str(expected)


def has_write_capability(module_text: str) -> bool:
    lowered = module_text.lower()
    blocked_call_patterns = [
        r"\bsubmit_order\s*\(",
        r"\bplace_order\s*\(",
        r"\bcancel_order\s*\(",
        r"\brequests\.post\s*\(",
        r"\bclient\.post\s*\(\s*['\"]/?orders",
    ]
    return any(re.search(pattern, lowered) for pattern in blocked_call_patterns)


def _safe_text(value, fallback=""):
    return sanitize_text(value, fallback)


def _as_bool(value):
    return str(value).strip().lower() in {"1", "true", "yes"}


def dashboard_app_auth_required() -> bool:
    app_auth_enabled = _as_bool(os.getenv("DASHBOARD_APP_AUTH_ENABLED", "true"))
    external_auth_enabled = _as_bool(os.getenv("DASHBOARD_EXTERNAL_AUTH_ENABLED", "false"))
    return app_auth_enabled or not external_auth_enabled


def _as_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def format_currency(value, default="$0.00"):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    sign = "-" if number < 0 else ""
    return f"{sign}${abs(number):,.2f}"


def format_percent(value, default="0.00%"):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    sign = "+" if number >= 0 else ""
    return f"{sign}{number:.2f}%"


def format_fraction_percent(value, default="0.00%"):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return f"{number * 100:.2f}%"


def build_account_display(view: dict[str, Any]) -> dict[str, str]:
    """Return one authoritative set of account labels for every dashboard shell."""
    if not bool(view.get("account_data_available")):
        return {
            "portfolio_value": "Unavailable",
            "cash": "Unavailable",
            "buying_power": "Unavailable",
            "open_positions": "—",
        }
    return {
        "portfolio_value": format_currency(view.get("portfolio_value")),
        "cash": format_currency(view.get("cash")),
        "buying_power": format_currency(view.get("buying_power")),
        "open_positions": str(int(view.get("open_positions") or 0)),
    }


def normalize_signal(signal):
    text = str(signal or "").strip().upper()
    if text in {"BUY", "HOLD", "SELL"}:
        return text
    return "HOLD" if not text else text


def friendly_status_text(value: Any, fallback="Unknown"):
    text = str(value or "").strip()
    if not text:
        return fallback
    if "." in text:
        text = text.split(".")[-1]
    text = text.replace("_", " ")
    return text.title()


def friendly_action_reason(value: Any, fallback="Waiting for the next cycle") -> str:
    raw = str(value or "").strip().lower()
    if not raw:
        return fallback
    explanations = {
        "no_crypto_order_selected": "No executable crypto order: no qualifying BUY and no held coin eligible to sell",
        "all_crypto_buy_candidates_already_open": "BUY candidates already have open orders",
        "crypto_sell_order_already_open": "A sell order is already open for the held coin",
        "insufficient_non_marginable_buying_power": "Not enough crypto buying power for the minimum order",
        "no_options_order_selected": "No option met entry or exit requirements",
        "options_trade_window_closed": "Options wait for regular US market hours",
        "options_level_2_required": "Alpaca options level 2 is required",
        "insufficient_options_buying_power": "Not enough options buying power",
        "no_liquid_option_contract": "Signal found, but no liquid contract passed the spread rules",
        "option_premium_exceeds_position_cap": "Contract premium exceeds the risk-adjusted position cap",
        "options_open_order_already_exists": "An entry order is already open for this contract",
        "options_close_order_already_open": "A closing order is already open for this contract",
        "daily_loss_stop": "Daily account loss reached the configured limit; new buys are paused while existing exits stay active",
        "consecutive_loss_cooldown": "Three consecutive losses triggered a 60-minute entry cooldown",
        "pnl_rules_clear": "P&L rules are armed and new entries are allowed",
    }
    return explanations.get(raw, friendly_status_text(raw, fallback))


def format_timestamp_eastern(value, fallback="Waiting for the next market-hours update"):
    return format_est(value, fallback)


def format_compact_timestamp(value, fallback="Waiting for the next market-hours update") -> dict[str, str]:
    dt = _parse_iso(value)
    if dt is None:
        return {
            "time": fallback,
            "date": "",
            "full": fallback,
            "relative": "",
        }
    now_ct = datetime.now(CENTRAL_TZ)
    dt_ct = dt.astimezone(CENTRAL_TZ)
    delta_seconds = max(int((now_ct - dt_ct).total_seconds()), 0)
    if delta_seconds < 90:
        relative = "Updated moments ago"
    elif delta_seconds < 3600:
        relative = f"Updated {delta_seconds // 60}m ago"
    else:
        relative = f"Updated {delta_seconds // 3600}h ago"
    return {
        "time": dt_ct.strftime("%I:%M %p CT").lstrip("0"),
        "date": f"{dt_ct.strftime('%B')} {dt_ct.day}, {dt_ct.year}",
        "full": dt_ct.strftime("%Y-%m-%d %I:%M:%S %p CT"),
        "relative": relative,
    }


def format_compact_countdown(countdown_text: str) -> str:
    parts = str(countdown_text or "00:00:00").split(":")
    try:
        hours = int(parts[0])
        minutes = int(parts[1])
    except Exception:
        return "0H 0M"
    return f"{hours}H {minutes:02d}M"


def build_status_bar_items(payload, view, clock):
    market_label = "MARKET OPEN" if clock.get("is_open") else "MARKET CLOSED"
    market_style = "healthy" if clock.get("is_open") else "neutral"
    signal = normalize_signal(view.get("generated_signal", "HOLD"))
    signal_style = "buy" if signal == "BUY" else "sell" if signal == "SELL" else "neutral"
    countdown_label = "NEXT CLOSE IN" if clock.get("is_open") else "NEXT OPEN IN"
    latest_run = (payload.get("latest_run") or {}).get("run_timestamp")
    latest_dt = _parse_iso(latest_run)
    next_run_text = "Waiting for next run"
    if latest_dt is not None:
        next_parts = format_compact_timestamp((latest_dt + timedelta(minutes=30)).isoformat())
        next_run_text = next_parts["time"]
    trading_mode = str(((payload.get("latest_run") or {}).get("trading_mode") or "PAPER")).upper()
    system_label = "SYSTEM ONLINE" if payload.get("db_connected") else "SYSTEM DEGRADED"
    system_style = "healthy" if payload.get("db_connected") else "warning"
    return [
        {"label": system_label, "style": system_style},
        {"label": market_label, "style": market_style},
        {"label": "PAPER", "style": "healthy"},
        {"label": "LIVE DETECTED" if trading_mode == "LIVE" else "LIVE BLOCKED", "style": "critical" if trading_mode == "LIVE" else "neutral"},
        {"label": f"CURRENT SIGNAL: {signal}", "style": signal_style},
        {"label": f"{countdown_label} {format_compact_countdown(clock.get('countdown', '00:00:00'))}", "style": "neutral"},
        {"label": f"NEXT SCHEDULED RUN: {next_run_text}", "style": "neutral"},
    ]


def classify_bot_health(latest_run):
    status = str((latest_run or {}).get("bot_status", "")).strip().lower()
    review_required = _as_bool((latest_run or {}).get("review_required"))
    if review_required or status == "error":
        return "Error", "error"
    if status == "warning":
        return "Warning", "warning"
    if status == "healthy":
        return "Healthy", "healthy"
    return "Warning", "warning"


def classify_market_status(latest_signal):
    if _as_bool((latest_signal or {}).get("market_open")):
        return "Open", "healthy"
    return "Closed", "neutral"


def classify_signal(signal):
    normalized = normalize_signal(signal)
    if normalized == "BUY":
        return "BUY", "buy"
    if normalized == "SELL":
        return "SELL", "sell"
    return "HOLD", "hold"


def market_display_value(value, latest_signal):
    if value is None:
        return "Waiting for the next market-hours update"
    if not _as_bool((latest_signal or {}).get("market_open")):
        return value
    return value


def calculate_daily_and_total_pl(portfolio_history):
    if not portfolio_history:
        return 0.0, 0.0
    values = [_as_float(item.get("portfolio_value"), 0.0) for item in portfolio_history]
    if not values:
        return 0.0, 0.0
    total_pl = values[-1] - values[0]
    if len(values) >= 2:
        daily_pl = values[-1] - values[-2]
    else:
        daily_pl = 0.0
    return daily_pl, total_pl


def moving_average_distance(short_ma, long_ma):
    return _as_float(short_ma) - _as_float(long_ma)


def empty_state_messages(payload, view):
    messages = []
    if not payload.get("recent_runs"):
        messages.append("No monitoring records available yet")
    if not payload.get("recent_orders"):
        messages.append("No paper orders yet")
    if not payload.get("signal_history"):
        messages.append("No signal history yet")
    if int(view.get("open_positions", 0)) == 0:
        messages.append("No open positions")
    return messages


def is_mobile_layout(viewport_width):
    try:
        return int(viewport_width) < 768
    except Exception:
        return False


def mobile_dashboard_requested(query_params=None) -> bool:
    """Return whether the dedicated phone command center was requested."""
    if _as_bool(os.getenv("DASHBOARD_FORCE_MOBILE", "false")):
        return True
    source = query_params
    if source is None and st is not None:
        source = getattr(st, "query_params", {})
    try:
        value = source.get("mobile", "")
    except (AttributeError, TypeError):
        value = ""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def build_run_history_rows(recent_runs, recent_orders):
    order_by_run_id = {}
    for order in recent_orders or []:
        run_id = order.get("run_id")
        if run_id and run_id not in order_by_run_id:
            order_by_run_id[run_id] = order

    rows = []
    for run in recent_runs or []:
        run_id = run.get("run_id")
        order = order_by_run_id.get(run_id, {})
        rows.append(
            {
                "Timestamp": format_timestamp_eastern(run.get("run_timestamp")),
                "Market Status": friendly_status_text(run.get("market_status"), "Unknown"),
                "Signal": normalize_signal(order.get("signal", "HOLD")),
                "Submitted": bool(_as_bool(run.get("submitted"))),
                "Symbol": run.get("symbol", "SPY"),
                "Notional": format_currency(run.get("notional"), "$0.00"),
                "Order Status": friendly_status_text(run.get("safe_order_status"), "Unknown"),
                "Stop Reason": _safe_text(run.get("stop_reason", ""), "Waiting for the next market-hours update"),
                "Review Required": bool(_as_bool(run.get("review_required"))),
                "Safe Error Message": _safe_text(run.get("safe_error_message", ""), ""),
            }
        )
    return rows


def build_order_rows(recent_orders):
    rows = []
    for order in recent_orders or []:
        rows.append(
            {
                "Timestamp": format_timestamp_eastern(order.get("event_timestamp")),
                "Symbol": order.get("symbol", "SPY"),
                "Signal": normalize_signal(order.get("signal", "HOLD")),
                "Submitted": bool(_as_bool(order.get("submitted"))),
                "Notional": format_currency(order.get("notional"), "$0.00"),
                "Order Status": friendly_status_text(order.get("safe_order_status"), "Unknown"),
                "Stop Reason": _safe_text(order.get("stop_reason", ""), "N/A"),
                "Review Required": bool(_as_bool(order.get("review_required"))),
            }
        )
    return rows


def load_research_summary(database_url: str | None = None, selected_run_id: str | None = None):
    try:
        database_value = database_url or os.getenv("DATABASE_URL")
        research_payload = fetch_research_dashboard_payload(database_value, selected_run_id=selected_run_id, database_factory=MonitoringDatabase)
        evaluation_payload = fetch_evaluation_dashboard_payload(database_value, database_factory=MonitoringDatabase)
        factor_attribution_payload = fetch_factor_attribution_dashboard_payload(database_value, database_factory=MonitoringDatabase)
        factor_intelligence_payload = fetch_factor_intelligence_dashboard_payload(database_value)
        walk_forward_payload = fetch_walk_forward_dashboard_payload(database_value)
        portfolio_research_payload = fetch_portfolio_research_dashboard_payload(database_value)
        strategy_lab_payload = fetch_strategy_lab_dashboard_payload(database_value)
        paper_validation_payload = fetch_paper_validation_dashboard_payload(database_value)
        research_payload["evaluation"] = evaluation_payload
        research_payload["factor_attribution"] = factor_attribution_payload
        research_payload["factor_intelligence"] = factor_intelligence_payload
        research_payload["walk_forward"] = walk_forward_payload
        research_payload["portfolio_research"] = portfolio_research_payload
        research_payload["strategy_lab"] = strategy_lab_payload
        research_payload["paper_validation"] = paper_validation_payload
        return research_payload
    except Exception as exc:  # pragma: no cover - defensive dashboard path
        logger.error("RESEARCH_DASHBOARD_QUERY_FAILURE type=%s message=%s", type(exc).__name__, exc)
        return {
            "db_connected": False,
            "latest_research_run": {},
            "recent_research_runs": [],
            "selected_research_run_id": selected_run_id,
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
                    "benchmark_symbol": BENCHMARK_SYMBOL,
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
        }


def render_strategy_laboratory_page():
    st.markdown("### STRATEGY LABORATORY — READ ONLY")
    payload = st.session_state.get("dashboard_research_payload") or {}
    strategy_lab = payload.get("strategy_lab") or {"db_connected": False, "total_runs": 0, "latest_run": {}, "results": [], "pairwise": []}
    latest_run = strategy_lab.get("latest_run") or {}
    results = list(strategy_lab.get("results") or [])
    pairwise = list(strategy_lab.get("pairwise") or [])
    summary = latest_run.get("summary") or {}

    overview_cols = st.columns(8)
    _metric_card(overview_cols[0], "Comparison Run", _safe_text(latest_run.get("run_id"), "N/A"), "neutral")
    _metric_card(overview_cols[1], "Strategies", len(latest_run.get("strategy_ids") or []), "neutral")
    _metric_card(overview_cols[2], "Horizon", latest_run.get("horizon", "N/A"), "neutral")
    _metric_card(overview_cols[3], "Benchmark", _safe_text(latest_run.get("benchmark"), "N/A"), "neutral")
    _metric_card(overview_cols[4], "Date Range", f"{_safe_text(latest_run.get('start_date'), 'N/A')} -> {_safe_text(latest_run.get('end_date'), 'N/A')}", "neutral")
    _metric_card(overview_cols[5], "Mode", _safe_text(latest_run.get("comparison_mode"), "N/A"), "neutral")
    _metric_card(overview_cols[6], "Common Snapshots", summary.get("common_snapshot_count", 0), "neutral")
    _metric_card(overview_cols[7], "Run Status", _safe_text(latest_run.get("status"), "unknown"), "warning")

    st.markdown("#### Leaderboard")
    leaderboard_rows = []
    for row in results:
        analytics = row.get("analytics") or {}
        scorecard = row.get("scorecard") or {}
        walk_forward = row.get("walk_forward") or {}
        leaderboard_rows.append(
            {
                "strategy": row.get("strategy_id"),
                "composite_score": scorecard.get("composite_score"),
                "overall_status": scorecard.get("overall_status"),
                "average_net_excess_return": analytics.get("average_net_excess_return"),
                "positive_net_excess_rate": analytics.get("positive_net_excess_rate"),
                "volatility": analytics.get("volatility"),
                "maximum_drawdown": analytics.get("maximum_drawdown"),
                "sharpe_like_ratio": analytics.get("sharpe_like_ratio"),
                "turnover": analytics.get("average_turnover"),
                "concentration": analytics.get("hhi"),
                "completed_walk_forward_windows": walk_forward.get("completed_windows"),
                "warnings": "; ".join(row.get("warnings") or []),
            }
        )
    st.dataframe(leaderboard_rows)

    detail = results[0] if results else {}
    st.markdown("#### Strategy Detail")
    st.dataframe([detail.get("definition") or {}])
    st.dataframe([detail.get("analytics") or {}])
    st.dataframe([detail.get("factor_exposure") or {}])
    st.dataframe((detail.get("scorecard") or {}).get("categories") or [])

    st.markdown("#### Pairwise Comparison")
    st.dataframe(pairwise)

    st.markdown("#### Walk-Forward")
    walk_rows = []
    for row in results:
        for window in (row.get("walk_forward") or {}).get("windows") or []:
            walk_rows.append(
                {
                    "strategy": row.get("strategy_id"),
                    "window": window.get("window_id"),
                    "training_net_excess": window.get("training_portfolio_excess_return"),
                    "validation_net_excess": window.get("validation_portfolio_excess_return"),
                    "degradation": window.get("degradation"),
                    "validation_drawdown": None,
                    "validation_turnover": window.get("turnover_change"),
                    "status": window.get("status"),
                    "warnings": "",
                }
            )
    st.dataframe(walk_rows)

    st.markdown("#### Regime Performance")
    regime_rows = []
    for row in results:
        for regime in row.get("regime") or []:
            regime_rows.append(regime)
    st.dataframe(regime_rows)

    st.markdown("#### Factor Exposure")
    exposure_rows = []
    for row in results:
        factor_exposure = row.get("factor_exposure") or {}
        exposure_rows.append({"strategy": row.get("strategy_id"), **(factor_exposure.get("difference_vs_baseline") or {})})
    st.dataframe(exposure_rows)

    st.markdown("#### Cost Analysis")
    cost_rows = []
    for row in results:
        analytics = row.get("analytics") or {}
        cost_rows.append(
            {
                "strategy": row.get("strategy_id"),
                "gross_return": analytics.get("average_gross_return"),
                "transaction_cost": analytics.get("average_estimated_transaction_cost"),
                "slippage": latest_run.get("transaction_cost_configuration", {}).get("slippage_bps"),
                "net_return": analytics.get("average_net_return"),
                "gross_excess": analytics.get("average_gross_excess_return"),
                "net_excess": analytics.get("average_net_excess_return"),
                "cost_drag": None if analytics.get("average_gross_return") is None or analytics.get("average_net_return") is None else round(float(analytics.get("average_gross_return") or 0.0) - float(analytics.get("average_net_return") or 0.0), 6),
            }
        )
    st.dataframe(cost_rows)

    st.markdown("#### Read-only strategy laboratory exports")
    export_payload = {
        "latest_run": latest_run,
        "leaderboard": leaderboard_rows,
        "results": results,
        "pairwise": pairwise,
        "walk_forward": walk_rows,
        "regime": regime_rows,
        "factor_exposure": exposure_rows,
        "cost_analysis": cost_rows,
    }
    export_blobs = {key: json.dumps(value, indent=2, sort_keys=True) for key, value in export_payload.items()}
    if hasattr(st, "download_button"):
        for label, rows, key, file_name in [
            ("Strategy lab run JSON", [latest_run] if latest_run else [], "latest_run", "strategy_lab_run.json"),
            ("Strategy leaderboard JSON", leaderboard_rows, "leaderboard", "strategy_lab_leaderboard.json"),
            ("Strategy pairwise JSON", pairwise, "pairwise", "strategy_lab_pairwise.json"),
            ("Strategy results JSON", results, "results", "strategy_lab_results.json"),
        ]:
            has_rows = bool(rows)
            if not has_rows:
                st.info(f"No data available for {label}")
            st.download_button(label, export_blobs[key], file_name=sanitize_identifier(file_name.replace(".json", "")) + ".json", mime="application/json", key=f"download_{key}", disabled=not has_rows)


def render_paper_validation_page():
    st.markdown("### PAPER VALIDATION - READ ONLY")
    payload = st.session_state.get("dashboard_research_payload") or {}
    paper_payload = payload.get("paper_validation") or {"db_connected": False, "approvals": [], "latest_run": {}, "latest_orders": [], "latest_position_snapshots": [], "history": []}
    latest_run = paper_payload.get("latest_run") or {}
    approvals = list(paper_payload.get("approvals") or [])
    orders = list(paper_payload.get("latest_orders") or [])
    snapshots = list(paper_payload.get("latest_position_snapshots") or [])
    history = list(paper_payload.get("history") or [])

    overview_cols = st.columns(9)
    _metric_card(overview_cols[0], "Latest Run", _safe_text(latest_run.get("run_id"), "N/A"), "neutral")
    _metric_card(overview_cols[1], "Strategy", _safe_text(latest_run.get("strategy_id"), "N/A"), "neutral")
    _metric_card(overview_cols[2], "Approval", _safe_text(latest_run.get("approval_id"), "N/A"), "neutral")
    _metric_card(overview_cols[3], "Mode", _safe_text(latest_run.get("mode"), "N/A"), "neutral")
    _metric_card(overview_cols[4], "Dry Run", _safe_text(latest_run.get("dry_run"), "N/A"), "warning")
    _metric_card(overview_cols[5], "Status", _safe_text(latest_run.get("status"), "N/A"), "warning")
    _metric_card(overview_cols[6], "Proposed", latest_run.get("proposed_order_count", 0), "neutral")
    _metric_card(overview_cols[7], "Submitted", latest_run.get("submitted_order_count", 0), "neutral")
    _metric_card(overview_cols[8], "Filled", latest_run.get("filled_order_count", 0), "healthy")

    st.markdown("#### Approval")
    st.dataframe(approvals)

    st.markdown("#### Run Metrics")
    st.dataframe(
        [
            {
                "run_id": latest_run.get("run_id"),
                "strategy": latest_run.get("strategy_id"),
                "approval_id": latest_run.get("approval_id"),
                "candidates": (latest_run.get("performance") or {}).get("candidate_count"),
                "target_holdings": (latest_run.get("configuration") or {}).get("target_holding_count"),
                "proposed": latest_run.get("proposed_order_count"),
                "approved": latest_run.get("approved_order_count"),
                "rejected": latest_run.get("rejected_order_count"),
                "submitted": latest_run.get("submitted_order_count"),
                "filled": latest_run.get("filled_order_count"),
                "failed": latest_run.get("failed_order_count"),
                "turnover": (latest_run.get("configuration") or {}).get("estimated_turnover"),
                "pre_cash": (latest_run.get("configuration") or {}).get("pre_trade_cash"),
                "post_cash": (latest_run.get("configuration") or {}).get("post_trade_cash"),
                "duration": (latest_run.get("performance") or {}).get("total_duration"),
            }
        ]
    )

    st.markdown("#### Orders")
    st.dataframe(orders)

    st.markdown("#### Positions")
    position_rows = []
    if snapshots:
        latest_positions = (snapshots[-1] or {}).get("positions") or {}
        for symbol, row in sorted(latest_positions.items()):
            position_rows.append(
                {
                    "symbol": symbol,
                    "planned_quantity": None,
                    "actual_quantity": row.get("quantity"),
                    "difference": None,
                    "planned_weight": None,
                    "actual_weight": row.get("weight"),
                    "weight_difference": None,
                    "reconciliation_status": (snapshots[-1] or {}).get("reconciliation_status"),
                }
            )
    st.dataframe(position_rows)

    st.markdown("#### Risk Rejections")
    grouped_rejections: dict[str, int] = {}
    for order in orders:
        if str(order.get("risk_status") or "") == "rejected":
            reason = str(order.get("risk_reason") or "unknown")
            grouped_rejections[reason] = grouped_rejections.get(reason, 0) + 1
    st.dataframe([{"reason": key, "count": value} for key, value in sorted(grouped_rejections.items())])

    st.markdown("#### Reconciliation")
    latest_snapshot = snapshots[-1] if snapshots else {}
    st.dataframe(
        [
            {
                "mismatch_count": None,
                "cash_difference": None,
                "buying_power_difference": None,
                "unfilled_count": None,
                "failed_count": latest_run.get("failed_order_count", 0),
                "final_status": latest_snapshot.get("reconciliation_status"),
                "warnings": "; ".join(latest_snapshot.get("warnings") or []),
            }
        ]
    )

    st.markdown("#### History")
    st.dataframe(history)

    st.markdown("#### Read-only paper validation exports")
    export_payload = {
        "latest_run": latest_run,
        "approvals": approvals,
        "orders": orders,
        "position_snapshots": snapshots,
        "history": history,
    }
    export_blobs = {key: json.dumps(value, indent=2, sort_keys=True) for key, value in export_payload.items()}
    if hasattr(st, "download_button"):
        for label, rows, key, file_name in [
            ("Paper validation run JSON", [latest_run] if latest_run else [], "latest_run", "paper_validation_run.json"),
            ("Paper approvals JSON", approvals, "approvals", "paper_validation_approvals.json"),
            ("Paper orders JSON", orders, "orders", "paper_validation_orders.json"),
            ("Paper history JSON", history, "history", "paper_validation_history.json"),
        ]:
            has_rows = bool(rows)
            if not has_rows:
                st.info(f"No data available for {label}")
            st.download_button(label, export_blobs[key], file_name=sanitize_identifier(file_name.replace(".json", "")) + ".json", mime="application/json", key=f"download_{key}", disabled=not has_rows)


def render_portfolio_research_page():
    st.markdown("### PORTFOLIO RESEARCH — READ ONLY")
    payload = st.session_state.get("dashboard_research_payload") or {}
    portfolio_payload = payload.get("portfolio_research") or {"db_connected": False, "total_runs": 0, "latest_run": {}, "snapshots": []}
    latest_run = portfolio_payload.get("latest_run") or {}
    snapshots = list(portfolio_payload.get("snapshots") or [])
    analytics = latest_run.get("analytics") or {}
    comparison = latest_run.get("method_comparison") or []
    walk_forward = latest_run.get("walk_forward") or {}

    overview_cols = st.columns(7)
    _metric_card(overview_cols[0], "Horizon", latest_run.get("horizon", "N/A"), "neutral")
    _metric_card(overview_cols[1], "Method", _safe_text(latest_run.get("weighting_method"), "N/A"), "neutral")
    _metric_card(overview_cols[2], "Portfolios", analytics.get("portfolio_count", 0), "neutral")
    _metric_card(overview_cols[3], "Completed", analytics.get("completed_portfolio_count", 0), "healthy")
    _metric_card(overview_cols[4], "Skipped", analytics.get("skipped_portfolio_count", 0), "warning")
    _metric_card(overview_cols[5], "Avg Holdings", analytics.get("average_number_of_holdings", 0), "neutral")
    _metric_card(overview_cols[6], "Avg Cash", analytics.get("average_cash_weight", 0), "neutral")

    st.markdown("#### Method Comparison")
    st.dataframe(comparison)

    st.markdown("#### Portfolio History")
    history_rows = []
    for row in snapshots:
        concentration = row.get("concentration_metrics") or {}
        history_rows.append(
            {
                "formation_date": row.get("formation_date"),
                "research_run_id": row.get("research_run_id"),
                "holding_count": row.get("holding_count"),
                "invested_weight": row.get("invested_weight"),
                "cash_weight": row.get("cash_weight"),
                "portfolio_return": row.get("portfolio_return"),
                "benchmark_return": row.get("benchmark_return"),
                "excess_return": row.get("excess_return"),
                "turnover": row.get("turnover"),
                "maximum_position": row.get("maximum_position"),
                "largest_sector": concentration.get("largest_sector_weight"),
                "status": row.get("status"),
                "warnings": "; ".join(row.get("warnings") or []),
            }
        )
    st.dataframe(history_rows)

    selected_snapshot = snapshots[0] if snapshots else {}
    st.markdown("#### Holdings Drill-down")
    st.dataframe(selected_snapshot.get("holdings") or [])

    st.markdown("#### Concentration")
    st.dataframe([selected_snapshot.get("concentration_metrics") or {}])

    st.markdown("#### Sector Attribution")
    st.dataframe(selected_snapshot.get("sector_contribution") or [])

    st.markdown("#### Symbol Attribution")
    st.dataframe(selected_snapshot.get("symbol_contribution") or [])

    st.markdown("#### Walk-Forward Portfolio Validation")
    st.dataframe(walk_forward.get("windows") or [])

    warning_rows = []
    for row in snapshots:
        for warning in row.get("warnings") or []:
            warning_rows.append({"formation_date": row.get("formation_date"), "warning": warning})
    st.markdown("#### Warnings")
    st.dataframe(warning_rows)

    st.markdown("#### Read-only portfolio research exports")
    export_payload = {
        "latest_run": latest_run,
        "method_comparison": comparison,
        "portfolio_history": history_rows,
        "holdings": selected_snapshot.get("holdings") or [],
        "concentration": selected_snapshot.get("concentration_metrics") or {},
        "sector_attribution": selected_snapshot.get("sector_contribution") or [],
        "symbol_attribution": selected_snapshot.get("symbol_contribution") or [],
        "walk_forward": walk_forward,
    }
    export_blobs = {key: json.dumps(value, indent=2, sort_keys=True) for key, value in export_payload.items()}
    if hasattr(st, "download_button"):
        for label, rows, key, file_name in [
            ("Portfolio run JSON", [latest_run] if latest_run else [], "latest_run", "portfolio_research_run.json"),
            ("Method comparison JSON", comparison, "method_comparison", "portfolio_method_comparison.json"),
            ("Portfolio history JSON", history_rows, "portfolio_history", "portfolio_history.json"),
            ("Portfolio holdings JSON", selected_snapshot.get("holdings") or [], "holdings", "portfolio_holdings.json"),
        ]:
            has_rows = bool(rows)
            if not has_rows:
                st.info(f"No data available for {label}")
            st.download_button(label, export_blobs[key], file_name=sanitize_identifier(file_name.replace(".json", "")) + ".json", mime="application/json", key=f"download_{key}", disabled=not has_rows)


def render_factor_attribution_page():
    st.markdown("### FACTOR ATTRIBUTION — READ ONLY")
    payload = st.session_state.get("dashboard_research_payload") or {}
    factor_payload = payload.get("factor_attribution") or {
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
    }
    analytics = factor_payload.get("factor_attribution_analytics") or {}
    factor_options = list(factor_payload.get("factor_options") or [])
    if not factor_options:
        factor_options = ["overall_score", "confidence", "trend_score", "momentum_score", "volatility_score", "liquidity_score", "market_regime_score", "risk_quality_score", "rank", "signal", "market_regime", "sector"]
    horizon_options = ["1d", "5d", "10d", "20d"]
    control_cols = st.columns(2)
    selected_horizon = control_cols[0].selectbox("Attribution horizon", horizon_options, index=horizon_options.index(factor_payload.get("selected_horizon", "20d")) if factor_payload.get("selected_horizon", "20d") in horizon_options else len(horizon_options) - 1, key="dashboard_factor_attribution_horizon")
    selected_factor = control_cols[1].selectbox("Factor", factor_options, index=factor_options.index(factor_payload.get("selected_factor", factor_options[0])) if factor_payload.get("selected_factor", factor_options[0]) in factor_options else 0, key="dashboard_factor_attribution_factor")

    strongest = analytics.get("strongest_predictive_factors") or []
    weakest = analytics.get("weakest_predictive_factors") or []
    importance = analytics.get("feature_importance_summary") or []
    correlations = analytics.get("factor_correlations") or []
    selected_factor_buckets = ((analytics.get("factor_bucket_analysis") or {}).get(selected_factor) or {}).get(selected_horizon) or []
    selected_distribution = (analytics.get("factor_distributions") or {}).get(selected_factor) or {}
    combinations = (analytics.get("top_factor_combinations") or {}).get(selected_horizon) or []
    warnings = analytics.get("minimum_sample_warnings") or []

    overview_cols = st.columns(4)
    _metric_card(overview_cols[0], "Tracked Factors", len(importance), "neutral")
    _metric_card(overview_cols[1], "Strong Signals", len(strongest), "healthy")
    _metric_card(overview_cols[2], "Weak Signals", len(weakest), "warning")
    _metric_card(overview_cols[3], "Low-Sample Warnings", len(warnings), "warning")

    top_cols = st.columns(2)
    with top_cols[0]:
        st.markdown("#### Strongest Predictive Factors")
        st.dataframe(strongest)
    with top_cols[1]:
        st.markdown("#### Weakest Predictive Factors")
        st.dataframe(weakest)

    st.markdown("#### Correlation Table")
    st.dataframe(correlations)

    selected_cols = st.columns(2)
    with selected_cols[0]:
        st.markdown(f"#### Bucket Analysis — {selected_factor} / {selected_horizon}")
        st.dataframe(selected_factor_buckets)
    with selected_cols[1]:
        st.markdown(f"#### Distribution — {selected_factor}")
        st.dataframe([selected_distribution] if selected_distribution else [])

    st.markdown("#### Top Factor Combinations")
    st.dataframe(combinations)

    st.markdown("#### Minimum Sample Warnings")
    st.dataframe(warnings[:50])

    st.markdown("#### Read-only attribution exports")
    export_payload = {
        "feature_importance_summary": importance,
        "factor_correlations": correlations,
        "selected_factor_bucket_analysis": selected_factor_buckets,
        "top_factor_combinations": combinations,
        "minimum_sample_warnings": warnings,
    }
    export_blobs = {key: json.dumps(value, indent=2, sort_keys=True) for key, value in export_payload.items()}
    if hasattr(st, "download_button"):
        for label, rows, key, file_name in [
            ("Feature importance JSON", importance, "feature_importance_summary", "feature_importance_summary.json"),
            ("Factor correlations JSON", correlations, "factor_correlations", "factor_correlations.json"),
            ("Bucket analysis JSON", selected_factor_buckets, "selected_factor_bucket_analysis", "factor_bucket_analysis.json"),
            ("Top factor combinations JSON", combinations, "top_factor_combinations", "top_factor_combinations.json"),
        ]:
            has_rows = bool(rows)
            if not has_rows:
                st.info(f"No data available for {label}")
            st.download_button(label, export_blobs[key], file_name=sanitize_identifier(file_name.replace(".json", "")) + ".json", mime="application/json", key=f"download_{key}", disabled=not has_rows)


def render_walk_forward_validation_page():
    st.markdown("### WALK-FORWARD VALIDATION — READ ONLY")
    payload = st.session_state.get("dashboard_research_payload") or {}
    walk_forward = payload.get("walk_forward") or {"db_connected": False, "total_validation_runs": 0, "latest_run": {}, "windows": []}
    latest_run = walk_forward.get("latest_run") or {}
    windows = list(walk_forward.get("windows") or [])
    scorecard = latest_run.get("scorecard") or {}
    categories = list(scorecard.get("categories") or [])
    performance = latest_run.get("performance") or {}
    factor_stability = list(latest_run.get("factor_stability_summary") or [])
    regime_robustness = list(latest_run.get("regime_robustness") or [])
    decay = latest_run.get("performance_decay") or {}

    overview_cols = st.columns(7)
    _metric_card(overview_cols[0], "Total Validation Runs", walk_forward.get("total_validation_runs", 0), "neutral")
    _metric_card(overview_cols[1], "Total Windows", latest_run.get("total_windows", 0), "neutral")
    _metric_card(overview_cols[2], "Completed Windows", latest_run.get("completed_windows", 0), "healthy")
    _metric_card(overview_cols[3], "Skipped Windows", latest_run.get("skipped_windows", 0), "warning")
    _metric_card(overview_cols[4], "Horizon", latest_run.get("horizon", "N/A"), "neutral")
    _metric_card(overview_cols[5], "Benchmark", _safe_text(latest_run.get("benchmark_symbol"), "N/A"), "neutral")
    _metric_card(overview_cols[6], "Overall Status", _safe_text(scorecard.get("overall_validation_status"), "insufficient_data"), "warning")

    meta_cols = st.columns(2)
    _metric_card(meta_cols[0], "Window Type", _safe_text(latest_run.get("window_type"), "N/A"), "neutral")
    _metric_card(meta_cols[1], "Duration (s)", f"{float(latest_run.get('duration_seconds') or 0.0):.4f}", "neutral")

    st.markdown("#### Scorecard")
    st.dataframe(categories)

    st.markdown("#### Window Performance")
    window_rows = []
    rolling_rows = []
    for window in windows:
        train_all = (window.get("training_metrics") or {}).get("all_candidates") or {}
        validation_all = (window.get("validation_metrics") or {}).get("all_candidates") or {}
        degradation_all = (window.get("degradation_metrics") or {}).get("average_excess_return") or {}
        window_rows.append(
            {
                "window_id": window.get("window_id"),
                "training_period": f"{window.get('training_start_date')} -> {window.get('training_end_date')}",
                "validation_period": f"{window.get('validation_start_date')} -> {window.get('validation_end_date')}",
                "training_count": window.get("training_observation_count", 0),
                "validation_count": window.get("validation_observation_count", 0),
                "training_average_excess_return": train_all.get("average_excess_return"),
                "validation_average_excess_return": validation_all.get("average_excess_return"),
                "degradation": degradation_all.get("validation_degradation"),
                "training_positive_excess_rate": train_all.get("positive_excess_rate"),
                "validation_positive_excess_rate": validation_all.get("positive_excess_rate"),
                "training_sharpe_like_ratio": train_all.get("sharpe_like_ratio"),
                "validation_sharpe_like_ratio": validation_all.get("sharpe_like_ratio"),
                "status": window.get("status"),
            }
        )
        rolling_rows.append(
            {
                "window_id": window.get("window_id"),
                "validation_average_excess_return": validation_all.get("average_excess_return"),
                "validation_positive_excess_rate": validation_all.get("positive_excess_rate"),
                "validation_volatility": validation_all.get("excess_standard_deviation"),
                "validation_sharpe_like_ratio": validation_all.get("sharpe_like_ratio"),
                "cumulative_validation_excess_return": validation_all.get("cumulative_excess_return"),
            }
        )
    st.dataframe(window_rows)

    st.markdown("#### Rolling Performance")
    st.dataframe(rolling_rows)

    st.markdown("#### Factor Stability")
    st.dataframe(factor_stability)

    st.markdown("#### Regime Robustness")
    st.dataframe(regime_robustness)

    st.markdown("#### Performance Decay")
    st.dataframe([decay] if decay else [])

    st.markdown("#### Warnings")
    warning_rows = []
    for window in windows:
        for warning in window.get("warnings") or []:
            warning_rows.append({"window_id": window.get("window_id"), "warning": warning})
    st.dataframe(warning_rows)

    st.markdown("#### Read-only walk-forward exports")
    export_payload = {
        "latest_run": latest_run,
        "windows": windows,
        "scorecard": scorecard,
        "factor_stability_summary": factor_stability,
        "regime_robustness": regime_robustness,
        "performance_decay": decay,
    }
    export_blobs = {key: json.dumps(value, indent=2, sort_keys=True) for key, value in export_payload.items()}
    if hasattr(st, "download_button"):
        for label, rows, key, file_name in [
            ("Walk-forward run JSON", [latest_run] if latest_run else [], "latest_run", "walk_forward_run.json"),
            ("Walk-forward windows JSON", windows, "windows", "walk_forward_windows.json"),
            ("Walk-forward scorecard JSON", categories, "scorecard", "walk_forward_scorecard.json"),
            ("Walk-forward factor stability JSON", factor_stability, "factor_stability_summary", "walk_forward_factor_stability.json"),
        ]:
            has_rows = bool(rows)
            if not has_rows:
                st.info(f"No data available for {label}")
            st.download_button(label, export_blobs[key], file_name=sanitize_identifier(file_name.replace(".json", "")) + ".json", mime="application/json", key=f"download_{key}", disabled=not has_rows)


def build_dashboard_view_model(payload):
    normalized_vm = build_normalized_view_model(payload)
    latest_run = payload.get("latest_run") or {}
    latest_success = payload.get("latest_success") or {}
    latest_signal = payload.get("latest_signal") or {}
    latest_account = payload.get("latest_account") or {}
    account_data_available = bool(
        latest_account
        and any(
            latest_account.get(field) is not None
            for field in ("portfolio_value", "equity", "cash", "buying_power")
        )
    )
    account_data_error = _safe_text(payload.get("broker_sync_error"), "")
    starting_account = payload.get("starting_account") or {}
    portfolio_history = payload.get("portfolio_history") or []

    bot_health_text, bot_health_style = classify_bot_health(latest_run)
    account_market_open = latest_account.get("market_open")
    market_state = (
        {"market_open": account_market_open}
        if account_market_open is not None
        else latest_signal
    )
    market_text, market_style = classify_market_status(market_state)
    signal_text, signal_style = classify_signal(latest_signal.get("generated_signal"))
    historical_daily_pl, historical_total_pl = calculate_daily_and_total_pl(portfolio_history)
    broker_day_pl = latest_account.get("day_pl")
    daily_pl = _as_float(broker_day_pl, historical_daily_pl) if broker_day_pl is not None else historical_daily_pl
    open_pl = _as_float(latest_account.get("unrealized_paper_pl"), 0.0)
    closed_pl = _as_float(latest_account.get("realized_paper_pl"), 0.0)
    closed_by_asset = dict((payload.get("paper_tuning") or {}).get("closed_trades_by_asset") or {})
    account_pnl_policy = evaluate_account_pnl_policy(
        latest_account,
        settings=settings_from_environment(
            maximum_position_percent=10.0,
            trading_mode=(
                "LIVE"
                if LIVE_DASHBOARD_PROCESS or payload.get("dashboard_data_profile") == "live-micro-account"
                else "PAPER"
            ),
        ),
    )
    dashboard_pnl_policy = account_pnl_policy
    stock_closed = dict(closed_by_asset.get("stocks") or {})
    crypto_closed = dict(closed_by_asset.get("crypto") or {})
    options_closed = dict(closed_by_asset.get("options") or {})
    total_pl = open_pl + closed_pl
    current_portfolio_value = _as_float(latest_account.get("portfolio_value"), 0.0)
    fallback_starting_value = _as_float((portfolio_history[0] if portfolio_history else {}).get("portfolio_value"), 0.0)
    bot_starting_value = _as_float(starting_account.get("portfolio_value"), fallback_starting_value)
    account_change_since_tracking = (
        current_portfolio_value - bot_starting_value
        if bot_starting_value > 0
        else total_pl
    )
    # The dashboard's headline result is intentionally closed-trade P/L only.
    # Open positions can change account value, but they have not made or lost
    # money for the bot until the exit order fills and the trade is recorded.
    has_asset_breakdown = bool(closed_by_asset)
    bot_net_pl = _as_float(stock_closed.get("net_pnl"), 0.0) if has_asset_breakdown else closed_pl
    previous_portfolio = (
        _as_float(portfolio_history[-2].get("portfolio_value"), 0.0)
        if len(portfolio_history) >= 2
        else _as_float(latest_account.get("last_equity"), None)
    )

    signal_history = payload.get("signal_history") or []
    recent_prices = [
        _as_float(item.get("latest_price"), None)
        for item in signal_history
        if _as_float(item.get("latest_price"), None) is not None
    ]
    previous_price = recent_prices[-2] if len(recent_prices) >= 2 else None

    mission_signal_counts = {"BUY": 0, "HOLD": 0, "SELL": 0}
    for item in signal_history:
        normalized = normalize_signal(item.get("generated_signal"))
        mission_signal_counts[normalized] = mission_signal_counts.get(normalized, 0) + 1

    recent_orders = payload.get("recent_orders") or []
    blocked_orders = len([o for o in recent_orders if not _as_bool(o.get("submitted"))])
    submitted_orders = len([o for o in recent_orders if _as_bool(o.get("submitted"))])
    daily_notional_used = _as_float(latest_signal.get("daily_submitted_notional"), 0.0)
    remaining_order_capacity = max(MAX_DAILY_ORDERS - int(latest_signal.get("daily_submitted_order_count") or 0), 0)
    position_rows = list(latest_account.get("positions") or [])
    stock_position_rows = [
        item
        for item in position_rows
        if "crypto" not in str((item or {}).get("asset_class") or "").lower()
        and "option" not in str((item or {}).get("asset_class") or "").lower()
        and "/" not in str((item or {}).get("symbol") or "")
    ]
    open_position_value = _as_float(
        sum(abs(_as_float(item.get("market_value"), 0.0)) for item in stock_position_rows),
        0.0,
    )

    return {
        "bot_health": {"label": bot_health_text, "style": bot_health_style},
        "market_status": {"label": market_text, "style": market_style},
        "market_is_open": _as_bool(market_state.get("market_open")),
        "signal": {"label": signal_text, "style": signal_style},
        "last_successful_run": format_timestamp_eastern(latest_success.get("run_timestamp")),
        "trading_mode": friendly_status_text(latest_run.get("trading_mode"), "Paper"),
        "review_required": bool(_as_bool(latest_run.get("review_required"))),
        "latest_stop_reason": _safe_text(latest_run.get("stop_reason"), "Waiting for the next market-hours update"),
        "latest_safe_error_message": _safe_text(latest_run.get("safe_error_message"), ""),
        "last_run_timestamp": format_timestamp_eastern(latest_run.get("run_timestamp")),
        "last_successful_run_timestamp": format_timestamp_eastern(latest_success.get("run_timestamp")),
        "daily_submitted_order_count": int(latest_signal.get("daily_submitted_order_count") or 0),
        "daily_submitted_notional": _as_float(latest_signal.get("daily_submitted_notional"), 0.0),
        "latest_spy_price": market_display_value(latest_signal.get("latest_price"), latest_signal),
        "latest_market_data_timestamp": format_timestamp_eastern(latest_signal.get("latest_market_data_timestamp"), "Waiting for the next market-hours update"),
        "short_moving_average": market_display_value(latest_signal.get("short_moving_average"), latest_signal),
        "long_moving_average": market_display_value(latest_signal.get("long_moving_average"), latest_signal),
        "generated_signal": signal_text,
        "trade_or_skip_reason": _safe_text(latest_signal.get("trade_or_skip_reason"), "Waiting for the next market-hours update"),
        "cooldown_status": friendly_status_text(latest_signal.get("cooldown_status"), "Unknown"),
        "duplicate_signal_status": friendly_status_text(latest_signal.get("duplicate_signal_status"), "Unknown"),
        "pending_order_status": friendly_status_text(latest_signal.get("pending_order_status"), "Unknown"),
        "daily_loss_stop_status": friendly_status_text(latest_signal.get("daily_loss_stop_status"), "Unknown"),
        "pnl_policy": dashboard_pnl_policy,
        "pnl_policy_status": _safe_text(dashboard_pnl_policy.get("status"), "ARMED"),
        "pnl_policy_reason": _safe_text(dashboard_pnl_policy.get("reason"), "pnl_rules_clear"),
        "portfolio_value": current_portfolio_value,
        "cash": _as_float(latest_account.get("cash"), 0.0),
        "buying_power": _as_float(latest_account.get("buying_power"), 0.0),
        "unrealized_paper_pl": open_pl,
        "realized_paper_pl": closed_pl,
        "closed_trade_count": int(stock_closed.get("closed_trades") or 0) if has_asset_breakdown else int(latest_account.get("closed_trade_count") or 0),
        "all_asset_closed_trade_count": int(latest_account.get("closed_trade_count") or 0),
        "stock_realized_pl": _as_float(stock_closed.get("net_pnl"), 0.0),
        "stock_closed_trade_count": int(stock_closed.get("closed_trades") or 0),
        "crypto_realized_pl": _as_float(crypto_closed.get("net_pnl"), 0.0),
        "crypto_closed_trade_count": int(crypto_closed.get("closed_trades") or 0),
        "options_realized_pl": _as_float(options_closed.get("net_pnl"), 0.0),
        "options_closed_trade_count": int(options_closed.get("closed_trades") or 0),
        "open_positions": len(stock_position_rows),
        "account_status": friendly_status_text(latest_account.get("account_status"), "Unknown"),
        "account_source": _safe_text(latest_account.get("source"), "monitoring database"),
        "account_data_available": account_data_available,
        "account_data_status": "Available" if account_data_available else "Unavailable",
        "account_data_error": account_data_error,
        "account_snapshot_timestamp": latest_account.get("snapshot_timestamp"),
        "dashboard_data_profile": _safe_text(payload.get("dashboard_data_profile"), "unspecified"),
        "short_positions": sum(1 for item in stock_position_rows if _as_float(item.get("quantity"), 0.0) < 0),
        "today_pl": daily_pl,
        "account_balance_change": _as_float(latest_account.get("account_balance_change"), daily_pl),
        "intraday_adjustments": _as_float(latest_account.get("intraday_adjustments"), 0.0),
        "total_pl": total_pl,
        "bot_net_pl": bot_net_pl,
        "bot_starting_value": bot_starting_value,
        "bot_tracking_started_at": starting_account.get("snapshot_timestamp") or (portfolio_history[0] if portfolio_history else {}).get("snapshot_timestamp"),
        "account_change_since_tracking": account_change_since_tracking,
        "ma_distance": moving_average_distance(latest_signal.get("short_moving_average"), latest_signal.get("long_moving_average")),
        "previous_portfolio_value": previous_portfolio,
        "previous_spy_price": previous_price,
        "signal_strength": build_signal_strength(moving_average_distance(latest_signal.get("short_moving_average"), latest_signal.get("long_moving_average"))),
        "open_position_value": open_position_value,
        "mission_summary": {
            "runs_completed": len(payload.get("recent_runs") or []),
            "signal_counts": mission_signal_counts,
            "submitted_orders": submitted_orders,
            "blocked_orders": blocked_orders,
            "daily_notional_used": daily_notional_used,
            "remaining_order_capacity": remaining_order_capacity,
            "latest_stop_reason": _safe_text(latest_run.get("stop_reason"), "Waiting for the next market-hours update"),
        },
        "risk_matrix": normalized_vm.risk_matrix,
        "operations": normalized_vm.operations,
        "intelligence": normalized_vm.intelligence,
        "freshness": normalized_vm.freshness,
    }


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _seconds_since_iso(value) -> int | None:
    dt = _parse_iso(value)
    if dt is None:
        return None
    return max(int((datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds()), 0)


def _human_age(value) -> str:
    seconds = _seconds_since_iso(value)
    if seconds is None:
        return "Unknown"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    return f"{seconds // 3600}h"


def _runner_pid_from_lock() -> int | None:
    try:
        config = load_deployment_config()
        lock_path = Path(config.database_path).with_suffix(".continuous.lock")
        if not lock_path.exists():
            return None
        payload = json.loads(lock_path.read_text(encoding="utf-8"))
        pid = _safe_int(payload.get("pid"), 0)
        return pid if pid > 0 else None
    except Exception:
        return None


def build_monitor_status_snapshot(payload, view):
    latest_run = payload.get("latest_run") or {}
    latest_signal = payload.get("latest_signal") or {}
    latest_account = payload.get("latest_account") or {}
    latest_scanner_run = payload.get("latest_scanner_run") or {}
    recent_orders = payload.get("recent_orders") or []
    scanner_rejections = payload.get("scanner_rejections") or []
    service_health = payload.get("service_health") or {}

    trading_mode = str((latest_run.get("trading_mode") or os.getenv("TRADING_MODE") or "PAPER")).upper()
    dry_run = _as_bool(os.getenv("CONTINUOUS_RUNNER_DRY_RUN", "true"))
    paper_execution_enabled = _as_bool(os.getenv("PAPER_EXECUTION_ENABLED", "false"))
    controlled_validation = _as_bool(os.getenv("CONTROLLED_PAPER_VALIDATION", "false"))
    kill_switch = _as_bool(
        os.getenv("LIVE_KILL_SWITCH", "true")
        if trading_mode == "LIVE"
        else os.getenv("KILL_SWITCH", "false")
    )
    last_scan_start_raw = latest_scanner_run.get("started_at")
    last_scan_finish_raw = latest_scanner_run.get("completed_at") or latest_signal.get("snapshot_timestamp")
    last_scan = last_scan_finish_raw
    last_broker = latest_account.get("snapshot_timestamp") or latest_run.get("run_timestamp")
    last_order_event = (recent_orders[0] if recent_orders else {}).get("event_timestamp")
    last_error = ""
    for row in payload.get("recent_runs") or []:
        if str(row.get("bot_status") or "").strip().lower() == "error":
            last_error = row.get("safe_error_message") or row.get("stop_reason") or row.get("run_timestamp")
            break
    if not last_error:
        last_error = view.get("latest_safe_error_message") or "None"

    heartbeat_seconds = _seconds_since_iso(latest_run.get("run_timestamp"))
    heartbeat_stale = heartbeat_seconds is None or heartbeat_seconds > 60 * 30

    current_market_date = str(
        latest_signal.get("market_date")
        or latest_run.get("market_date")
        or datetime.now(timezone.utc).date().isoformat()
    )

    orders_requested_today = 0
    orders_submitted_today = 0
    orders_filled_today = 0
    for row in recent_orders:
        if str(row.get("market_date") or "") != current_market_date:
            continue
        if trading_mode == "LIVE":
            # Broker history also contains protective exits and canceled bracket legs.
            # The live entry counter must describe bot buy submissions only.
            if str(row.get("side") or row.get("signal") or "").strip().upper() != "BUY":
                continue
            if not str(row.get("client_order_id") or "").strip().lower().startswith("qtb-live-micro-"):
                continue
        orders_requested_today += 1
        if int(row.get("submitted") or 0) == 1:
            orders_submitted_today += 1
        status = str(row.get("safe_order_status") or "").strip().lower()
        if status in {"filled", "partially_filled"}:
            orders_filled_today += 1
    live_readiness = payload.get("live_readiness") or {}
    if (
        trading_mode == "LIVE"
        and "orders_submitted_today" in live_readiness
        and str(latest_run.get("run_timestamp") or "")[:10] == current_market_date
    ):
        # The runner's state covers the full day; broker history can be truncated.
        orders_submitted_today = _safe_int(live_readiness.get("orders_submitted_today"), 0)

    latest_rejection_reason = "None"
    if scanner_rejections:
        latest_rejection_reason = (
            scanner_rejections[0].get("reason")
            or scanner_rejections[0].get("rejection_reason")
            or scanner_rejections[0].get("rejection_reasons_json")
            or "None"
        )

    autonomous_enabled = bool(
        trading_mode == "PAPER"
        and paper_execution_enabled
        and (not dry_run)
        and (not kill_switch)
    )
    live_submission_enabled = bool(
        trading_mode == "LIVE"
        and _as_bool(os.getenv("LIVE_TRADING_ENABLED", "false"))
        and _as_bool(os.getenv("ALPACA_LIVE_ORDER_SUBMISSION_ENABLED", "false"))
        and (not kill_switch)
    )
    entry_submission_enabled = autonomous_enabled or live_submission_enabled

    scan_duration_seconds = None
    try:
        scan_duration_seconds = float(latest_scanner_run.get("duration_seconds") or 0.0)
    except (TypeError, ValueError):
        scan_duration_seconds = None

    runner_recent_and_healthy = bool(
        latest_run
        and not heartbeat_stale
        and view.get("bot_health", {}).get("style") != "error"
    )
    return {
        "bot_service": "RUNNING" if service_health.get("continuous_service_active") or runner_recent_and_healthy else "STOPPED",
        "dashboard_service": "RUNNING",
        "trading_mode": trading_mode,
        "autonomous_paper_trading": "ENABLED" if autonomous_enabled else "DISABLED",
        "live_order_submission": "ENABLED" if live_submission_enabled else "DISABLED",
        "entry_submission": "ENABLED" if entry_submission_enabled else "DISABLED",
        "dry_run": "ON" if dry_run else "OFF",
        "paper_execution": "ENABLED" if paper_execution_enabled else "DISABLED",
        "controlled_validation": "ON" if controlled_validation else "OFF",
        "kill_switch": "ON" if kill_switch else "OFF",
        "last_scan": format_timestamp_eastern(last_scan),
        "last_scan_start": format_timestamp_eastern(last_scan_start_raw),
        "last_scan_finish": format_timestamp_eastern(last_scan_finish_raw),
        "scan_duration_seconds": scan_duration_seconds,
        "symbols_considered": int(latest_scanner_run.get("symbol_count") or 0),
        "candidates_selected": int(latest_scanner_run.get("eligible_count") or 0),
        "latest_rejection_reason": _safe_text(latest_rejection_reason, "None"),
        "orders_requested_today": int(orders_requested_today),
        "orders_submitted_today": int(orders_submitted_today),
        "orders_filled_today": int(orders_filled_today),
        "open_paper_positions": int(latest_account.get("open_positions") or 0),
        "last_broker_check": format_timestamp_eastern(last_broker),
        "last_order_event": format_timestamp_eastern(last_order_event),
        "last_error": _safe_text(last_error, "None"),
        "heartbeat_stale": heartbeat_stale,
    }


def build_compact_dashboard_summary(payload, view):
    """Build the small, decision-focused snapshot used by the default dashboard."""
    status = build_monitor_status_snapshot(payload, view)
    scanner = payload.get("latest_scanner_run") or {}
    top_candidates = payload.get("top_scanner_results") or []
    def _is_stock_row(row):
        asset_class = str((row or {}).get("asset_class") or "").strip().lower()
        symbol = str((row or {}).get("symbol") or "").strip().upper()
        client_order_id = str((row or {}).get("client_order_id") or "").strip().lower()
        return not (
            "crypto" in asset_class
            or "option" in asset_class
            or "/" in symbol
            or client_order_id.startswith("qtb-crypto-")
            or client_order_id.startswith("qtb-option-")
        )

    positions = [row for row in ((payload.get("latest_account") or {}).get("positions") or []) if _is_stock_row(row)]
    recent_orders = [row for row in (payload.get("recent_orders") or []) if _is_stock_row(row)]

    def _is_display_order(row):
        """Hide inactive bracket children that otherwise look like duplicate sells."""
        is_bracket_child = bool(
            str((row or {}).get("parent_order_id") or "").strip()
            or str((row or {}).get("parent_client_order_id") or "").strip()
        )
        if not is_bracket_child:
            return True
        status_text = str((row or {}).get("safe_order_status") or (row or {}).get("status") or "").strip().lower()
        return _as_float((row or {}).get("filled_quantity"), 0.0) > 0 or status_text == "filled"

    display_orders = [row for row in recent_orders if _is_display_order(row)]
    eligible = _safe_int(scanner.get("eligible_count"), 0)
    submitted = _safe_int(status.get("orders_submitted_today"), 0)
    data_profile = _safe_text(view.get("dashboard_data_profile"), "paper-account")
    order_mode = "LIVE" if "live" in data_profile.lower() else "PAPER"

    if submitted > 0:
        outcome = f"{submitted} {order_mode} order{'s' if submitted != 1 else ''} submitted today."
    elif eligible > 0:
        funnel = dict(scanner.get("candidate_funnel") or {})
        rejection_counts = dict(funnel.get("rejection_counts") or {})
        if rejection_counts:
            reason, count = max(
                rejection_counts.items(),
                key=lambda item: (_safe_int(item[1], 0), str(item[0])),
            )
            outcome = (
                f"Risk selection evaluated {_safe_int(funnel.get('evaluated_count'), 0)} candidates; "
                f"most common rejection: {str(reason).replace('_', ' ')} ({_safe_int(count, 0)})."
            )
        else:
            outcome = "Candidates passed the scanner; portfolio and risk checks did not submit an order."
    elif _safe_int(scanner.get("symbol_count"), 0) > 0:
        outcome = "The scan completed, but no candidate passed every rule."
    else:
        outcome = _safe_text(view.get("trade_or_skip_reason"), "Waiting for the next scan.")

    position_rows = []
    ordered_positions = sorted(
        positions,
        key=lambda row: abs(_as_float((row or {}).get("market_value"), 0.0)),
        reverse=True,
    )
    for position in ordered_positions:
        signed_quantity = _as_float(position.get("quantity"), 0.0)
        position_rows.append(
            {
                "Symbol": _safe_text(position.get("symbol"), "N/A"),
                "Asset": "Stock",
                "Direction": "SHORT" if signed_quantity < 0 else "LONG",
                "Quantity": round(abs(signed_quantity), 8),
                "Avg entry": format_currency(position.get("average_entry_price")),
                "Last": format_currency(position.get("current_price")),
                "Exposure": format_currency(abs(_as_float(position.get("market_value"), 0.0))),
                "Open P/L": format_currency(position.get("unrealized_pl")),
            }
        )

    order_rows = []
    for order in display_orders[:10]:
        side = str(order.get("side") or order.get("signal") or "").strip().upper()
        filled_quantity = abs(_as_float(order.get("filled_quantity"), 0.0))
        quantity = abs(_as_float(filled_quantity or order.get("quantity"), 0.0))
        fill_price = _as_float(order.get("average_fill_price"), 0.0)
        realized_pl = order.get("realized_profit_loss")
        order_rows.append(
            {
                "Time": format_timestamp_eastern(order.get("event_timestamp")),
                "Symbol": _safe_text(order.get("symbol"), "N/A"),
                "Asset": "Stock",
                "Side": side if side in {"BUY", "SELL"} else normalize_signal(side),
                "Quantity": round(quantity, 8),
                "Order type": friendly_status_text(order.get("order_type"), "Market"),
                "Fill price": format_currency(fill_price) if filled_quantity > 0 and fill_price > 0 else "Pending",
                "Realized P/L": format_currency(realized_pl) if realized_pl is not None else "—",
                "Status": friendly_status_text(order.get("safe_order_status") or order.get("status"), "Unknown"),
            }
        )

    top_candidate = top_candidates[0] if top_candidates else {}
    return {
        "status": status,
        "scan": {
            "status": friendly_status_text(scanner.get("status"), "Waiting"),
            "symbols": _safe_int(scanner.get("symbol_count"), 0),
            "eligible": eligible,
            "duration_seconds": round(_as_float(scanner.get("duration_seconds"), 0.0), 1),
            "top_candidate": _safe_text(top_candidate.get("symbol"), "None"),
            "completed_at": format_timestamp_eastern(scanner.get("completed_at")),
            "outcome": outcome,
        },
        "position_rows": position_rows,
        "order_rows": order_rows,
        "short_position_count": sum(1 for row in position_rows if row.get("Direction") == "SHORT"),
    }


def build_paper_tuning_scorecard(payload: dict[str, Any]) -> dict[str, Any]:
    """Return compact evidence metrics; never infer profitability from open trades."""
    scanner = dict(payload.get("latest_scanner_run") or {})
    tuning = dict(payload.get("paper_tuning") or {})
    validation = dict(tuning.get("validation") or {})
    closed = dict(tuning.get("closed_trades") or {})
    top_candidates = list(payload.get("top_scanner_results") or [])

    scanned = _safe_int(scanner.get("symbol_count") or scanner.get("success_count"), 0)
    eligible = _safe_int(scanner.get("eligible_count"), 0)
    proposed = _safe_int(validation.get("orders_proposed"), 0)
    submitted = _safe_int(validation.get("orders_submitted"), 0)
    filled = _safe_int(validation.get("orders_filled"), 0)
    closed_count = _safe_int(closed.get("closed_trades"), 0)
    winners = _safe_int(closed.get("winning_trades"), 0)
    win_rate = (winners / closed_count) if closed_count > 0 else None
    expectancy = _as_float(closed.get("expectancy"), 0.0) if closed_count > 0 else None
    known_sector_count = sum(
        1
        for row in top_candidates
        if str((row or {}).get("sector") or "").strip().lower() not in {"", "unknown", "n/a", "none"}
    )
    sector_coverage = (known_sector_count / len(top_candidates)) if top_candidates else None

    minimum_sample = 20
    if closed_count >= minimum_sample and expectancy is not None:
        evidence_status = "Positive evidence" if expectancy > 0 else "Needs retuning"
    elif closed_count > 0:
        evidence_status = f"Collecting evidence ({closed_count}/{minimum_sample} closed trades)"
    else:
        evidence_status = f"Collecting evidence (0/{minimum_sample} closed trades)"

    return {
        "evidence_status": evidence_status,
        "minimum_closed_trade_sample": minimum_sample,
        "metrics": [
            {"label": "Scanned", "value": scanned},
            {"label": "Eligible", "value": eligible},
            {"label": "Proposed", "value": proposed},
            {"label": "Submitted", "value": submitted},
            {"label": "Filled", "value": filled},
            {"label": "Closed", "value": closed_count},
        ],
        "scanned": scanned,
        "eligible": eligible,
        "proposed": proposed,
        "submitted": submitted,
        "filled": filled,
        "closed_trades": closed_count,
        "win_rate": win_rate,
        "expectancy": expectancy,
        "net_pnl": _as_float(closed.get("net_pnl"), 0.0),
        "sector_coverage": sector_coverage,
        "reconciliation_failures": _safe_int(validation.get("reconciliation_failures"), 0),
        "latest_position_reviews": list(tuning.get("latest_position_reviews") or []),
        "latest_notification": dict(tuning.get("latest_notification") or {}),
    }


def build_service_health_telemetry(payload, view):
    latest_run = payload.get("latest_run") or {}
    latest_scanner_run = payload.get("latest_scanner_run") or {}
    service_health = payload.get("service_health") or {}
    runner_pid = _runner_pid_from_lock()

    return {
        "continuous_runner_pid": runner_pid or "Unknown",
        "dashboard_pid": os.getpid(),
        "service_uptime": _human_age(latest_run.get("run_timestamp")),
        "restart_count": int(service_health.get("observed_runner_restarts_24h") or service_health.get("observed_runner_run_id_transitions") or 0),
        "scan_cycle_freshness": _human_age(latest_scanner_run.get("completed_at")),
        "database_availability": "Connected" if payload.get("db_connected") else "Disconnected",
        "broker_connectivity": "Connected" if _is_active_account_status(view.get("account_status")) else "Unavailable",
        "recent_error_count": int(service_health.get("recent_error_count_24h") or 0),
    }


def build_daily_decision_rows(report):
    counts = dict((report or {}).get("counts") or {})
    return [
        {"Outcome": label, "Cycles": int(counts.get(key) or 0)}
        for key, label in (
            ("market_closed", "Market closed"),
            ("risk_blocked", "Risk or entry gate blocked"),
            ("mixed_candidate_rejections", "Mixed signal and risk rejections"),
            ("no_qualifying_setup", "No qualifying setup"),
            ("order_submitted", "Order submitted"),
            ("broker_rejected", "Broker rejected order"),
            ("service_error", "Service error"),
            ("other", "Other"),
        )
    ]


def render_daily_decision_report(payload):
    if str(payload.get("dashboard_data_profile") or "") != "live-micro-account":
        return
    report = dict(payload.get("daily_cycle_report") or {})
    st.markdown("#### Today's live bot decisions")
    if not report.get("available"):
        last_day = str(report.get("last_observed_date_et") or "none")
        st.info(f"No recorded cycles for {report.get('date_et') or 'today'} ET. Last recorded day: {last_day}.")
        return
    st.caption(
        f"{report.get('date_et')} ET · {int(report.get('total_cycles') or 0)} recorded cycles · "
        f"latest {format_timestamp_eastern(report.get('last_recorded_at'))}. "
        "Counts start when this report is deployed; earlier cycles are not inferred."
    )
    st.dataframe(build_daily_decision_rows(report))
    st.caption(
        "Risk or entry gate blocked counts recorded before this classification update may include mixed "
        "signal and risk rejections. Historical cycles are not reclassified without per-cycle evidence."
    )
    reasons = dict(report.get("reason_counts") or {})
    if reasons:
        st.caption(
            "Observed reasons: "
            + ", ".join(f"{friendly_action_reason(reason)} ({count})" for reason, count in sorted(reasons.items()))
            + ". A closed-market cycle may also record a risk reason; its primary outcome remains Market closed."
        )
    candidate_scans = int(report.get("candidate_scans") or 0)
    if candidate_scans:
        st.markdown("##### Why candidate scans found no trade")
        st.caption(
            f"{candidate_scans} no-trade scans · {int(report.get('ranked_candidates') or 0)} ranked candidate evaluations · "
            f"{int(report.get('empty_ranked_scans') or 0)} scans with no ranked candidates. "
            "A symbol can be evaluated in multiple cycles; these counts are not distinct stocks or trades. "
            "Detail starts when this report version is deployed."
        )
        rejection_counts = dict(report.get("candidate_rejection_counts") or {})
        if rejection_counts:
            st.dataframe(
                [
                    {"Candidate rejection": friendly_action_reason(reason), "Evaluations": int(count)}
                    for reason, count in sorted(rejection_counts.items(), key=lambda item: (-int(item[1]), item[0]))
                ]
            )
        correlation_causes = dict(report.get("correlation_history_causes") or {})
        if correlation_causes:
            labels = {
                "missing_candidate_history": "Candidate daily history absent",
                "missing_held_peer_history": "Held stock daily history absent",
                "insufficient_overlapping_days": "Histories present but too few overlapping days",
            }
            st.caption("Correlation history diagnosis counts candidate–held-stock pairs, not trades.")
            st.dataframe(
                [
                    {"Correlation history gap": labels.get(reason, reason), "Pairs": int(count)}
                    for reason, count in sorted(correlation_causes.items())
                ]
            )
        signal_counts = dict(report.get("signal_reason_counts") or {})
        if signal_counts:
            st.caption("Strategy signal checks can overlap for the same candidate.")
            st.dataframe(
                [
                    {"Strategy signal check": friendly_action_reason(reason), "Evaluations": int(count)}
                    for reason, count in sorted(signal_counts.items(), key=lambda item: (-int(item[1]), item[0]))
                ]
            )


def build_shadow_exit_trial_scorecard(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize the read-only shadow-exit evidence supplied by the live runner."""
    raw_summary = payload.get("shadow_exit_trial_summary")
    summary = dict(raw_summary) if isinstance(raw_summary, dict) else {}
    raw_rows = [dict(row) for row in list(payload.get("live_exit_shadow") or []) if isinstance(row, dict)]

    def _first_value(*keys: str, default=None):
        for key in keys:
            value = summary.get(key)
            if value is not None and value != "":
                return value
        return default

    summary_present = bool(summary)
    status = _safe_text(summary.get("status"), "available" if summary_present else "unavailable").strip().lower()
    unavailable_statuses = {"unavailable", "not_evaluated", "error", "failed"}
    durable_evidence_available = summary_present and status not in unavailable_statuses

    # The current-cycle live_exit_shadow rows are transient diagnostics. They
    # must never be counted as durable trials when the ledger is unavailable.
    trial_count = max(_safe_int(_first_value("trial_count", "total_trials", default=0), 0), 0)
    open_trial_count = max(_safe_int(_first_value("open_trial_count", default=0), 0), 0)
    activated_count = max(_safe_int(_first_value("activated_count", "activated_trials", default=0), 0), 0)
    triggered_count = max(_safe_int(_first_value("triggered_count", "triggered_trials", default=0), 0), 0)
    comparable_count = max(
        _safe_int(_first_value("comparable_count", "completed_count", "completed_trials", default=0), 0),
        0,
    )
    completed_count = max(
        _safe_int(_first_value("completed_count", "completed_trials", default=comparable_count), comparable_count),
        0,
    )
    actual_closed_count = max(
        _safe_int(_first_value("actual_closed_count", default=comparable_count), comparable_count),
        0,
    )
    censored_count_present = "censored_count" in summary
    actual_closed_count_present = "actual_closed_count" in summary
    censored_count = max(_safe_int(_first_value("censored_count", default=0), 0), 0)
    censoring_accounted = actual_closed_count_present and censored_count_present
    censoring_consistent = (
        censoring_accounted and actual_closed_count == comparable_count + censored_count
    )
    censoring_rate_percent = (
        (censored_count / actual_closed_count) * 100.0
        if actual_closed_count > 0
        else (0.0 if censoring_accounted else None)
    )
    verified_count = max(
        _safe_int(_first_value("verified_observation_count", "verified_trials", default=0), 0),
        0,
    )
    unverified_count = max(
        _safe_int(_first_value("unverified_observation_count", "unverified_trials", default=0), 0),
        0,
    )
    coverage_raw = _first_value("coverage_percent", "verified_coverage_percent")
    coverage_percent = _as_float(coverage_raw, None)
    if coverage_percent is None:
        observation_count = verified_count + unverified_count
        coverage_percent = (verified_count / observation_count) * 100.0 if observation_count else None
    elif coverage_percent < 0:
        coverage_percent = 0.0
    elif coverage_percent > 100:
        coverage_percent = 100.0

    shadow_better_count = max(_safe_int(_first_value("shadow_better_count", default=0), 0), 0)
    shadow_better_rate = _as_float(
        _first_value("shadow_better_rate_percent", "shadow_better_rate"),
        None,
    )
    raw_by_strategy = summary.get("by_strategy") or {}
    if isinstance(raw_by_strategy, dict):
        by_strategy = [
            {**dict(row), "strategy_id": str(strategy_id)}
            for strategy_id, row in sorted(raw_by_strategy.items(), key=lambda item: str(item[0]))
            if isinstance(row, dict)
        ]
    else:
        by_strategy = []
        for raw_row in list(raw_by_strategy):
            if not isinstance(raw_row, dict):
                continue
            row = dict(raw_row)
            row["strategy_id"] = str(row.get("strategy_id") or row.get("strategy") or "UNSPECIFIED")
            by_strategy.append(row)

    minimum_comparable_trials = 30
    minimum_verified_coverage_percent = 90.0
    comparable_sample_sufficient = comparable_count >= minimum_comparable_trials
    coverage_sufficient = coverage_percent is not None and coverage_percent >= minimum_verified_coverage_percent
    # Censored closes are not decision-grade comparisons, but they do not make
    # the comparable subset unusable when they are explicitly and consistently
    # accounted for.  Keep the rate visible so the user can judge selection
    # effects instead of creating a checkpoint that can never recover after one
    # legitimately non-triggered close.
    no_hidden_censoring = censoring_consistent
    evidence_ready = (
        durable_evidence_available
        and comparable_sample_sufficient
        and coverage_sufficient
        and no_hidden_censoring
    )

    return {
        "should_render": bool(summary_present or raw_rows),
        "available": durable_evidence_available,
        "status": status,
        "error": _safe_text(summary.get("error") or summary.get("reason"), ""),
        "trial_count": trial_count,
        "open_trial_count": open_trial_count,
        "activated_count": activated_count,
        "triggered_count": triggered_count,
        "completed_count": completed_count,
        "actual_closed_count": actual_closed_count,
        "comparable_count": comparable_count,
        "censored_count": censored_count,
        "censoring_rate_percent": censoring_rate_percent,
        "censoring_accounted": censoring_accounted,
        "censoring_consistent": censoring_consistent,
        "verified_observation_count": verified_count,
        "unverified_observation_count": unverified_count,
        "coverage_percent": coverage_percent,
        "shadow_better_count": shadow_better_count,
        "shadow_better_rate_percent": shadow_better_rate,
        "mean_delta_pnl": _as_float(_first_value("mean_delta_pnl", "mean_pnl_delta"), None),
        "median_delta_pnl": _as_float(_first_value("median_delta_pnl", "median_pnl_delta"), None),
        "avoided_drawdown": _as_float(_first_value("avoided_drawdown", "total_drawdown_avoided"), None),
        "upside_forfeited": _as_float(_first_value("upside_forfeited", "total_upside_forfeited"), None),
        "minimum_completed_trials": minimum_comparable_trials,
        "minimum_comparable_trials": minimum_comparable_trials,
        "minimum_verified_coverage_percent": minimum_verified_coverage_percent,
        "comparable_sample_sufficient": comparable_sample_sufficient,
        "coverage_sufficient": coverage_sufficient,
        "no_hidden_censoring": no_hidden_censoring,
        "sample_sufficient": evidence_ready,
        "evidence_ready": evidence_ready,
        "by_strategy": by_strategy,
        "raw_rows": raw_rows,
    }


def build_public_shadow_exit_rows(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Remove broker/order identifiers from public shadow diagnostics."""
    private_fields = {
        "parent_order_id",
        "parent_client_order_id",
        "protective_stop_order_id",
    }
    return [
        {key: value for key, value in row.items() if key not in private_fields}
        for row in list(rows or [])
        if isinstance(row, dict)
    ]


def build_live_readiness_snapshot(payload, view):
    persisted = load_live_readiness_report()
    if persisted.get("gates"):
        status = str(persisted.get("status") or "BLOCKED").upper()
        display_status = {
            "READY_FOR_CONTROLLED_LAUNCH": "READY FOR CONTROLLED LAUNCH",
            "OBSERVING": "14-DAY PAPER OBSERVATION IN PROGRESS",
            "BLOCKED": "NOT READY — BLOCKERS REMAIN",
        }.get(status, "NOT READY")
        return {
            "gates": list(persisted.get("gates") or []),
            "overall_status": display_status,
            "status": status,
            "trading_mode": "PAPER",
            "dry_run": True,
            "gates_passed": int(persisted.get("gates_passed") or 0),
            "gates_total": int(persisted.get("gates_total") or 0),
            "matched_observation_days": int(persisted.get("matched_observation_days") or 0),
            "observation_days_required": int(persisted.get("observation_days_required") or 14),
            "blockers": list(persisted.get("blockers") or []),
            "updated_at": persisted.get("updated_at"),
            "live_orders_blocked": True,
        }

    latest_run = payload.get("latest_run") or {}
    latest_signal = payload.get("latest_signal") or {}
    latest_account = payload.get("latest_account") or {}
    recent_orders = payload.get("recent_orders") or []

    trading_mode = str((latest_run.get("trading_mode") or os.getenv("TRADING_MODE") or "PAPER")).upper()
    dry_run = _as_bool(os.getenv("CONTINUOUS_RUNNER_DRY_RUN", "true"))
    kill_switch = _as_bool(os.getenv("KILL_SWITCH", "false"))
    max_order_notional = _as_float(os.getenv("MAX_ORDER_NOTIONAL", latest_signal.get("max_daily_submitted_notional") or 0.0), 0.0)
    max_daily_orders = _safe_int(os.getenv("MAX_DAILY_ORDERS", latest_signal.get("max_daily_orders") or 0), 0)
    max_open_positions = _safe_int(os.getenv("MAX_OPEN_POSITIONS", 0), 0)
    max_daily_loss = _as_float(os.getenv("MAX_DAILY_LOSS", os.getenv("DAILY_MAX_LOSS", 0.0)), 0.0)

    has_live_credentials = bool(str(os.getenv("ALPACA_LIVE_API_KEY", "")).strip() and str(os.getenv("ALPACA_LIVE_API_SECRET", "")).strip())
    duplicate_protection = str(latest_signal.get("duplicate_signal_status") or "").strip().lower() not in {"", "unknown", "off", "disabled"}
    latest_order_test = None
    for row in recent_orders:
        status = str(row.get("safe_order_status") or "").strip().lower()
        if status in {"filled", "accepted", "new", "submitted"}:
            latest_order_test = row.get("event_timestamp")
            break

    latest_service_health = latest_run.get("run_timestamp")
    latest_broker_heartbeat = latest_account.get("snapshot_timestamp") or latest_run.get("run_timestamp")
    notification_ready = _as_bool(os.getenv("NOTIFICATIONS_ENABLED", "false"))
    dashboard_auth_enabled = (
        not dashboard_app_auth_required()
        or bool(str(os.getenv("DASHBOARD_PASSWORD", "")).strip())
    )
    https_enabled = _as_bool(os.getenv("DASHBOARD_PUBLIC_HTTPS_ENABLED", "false"))

    gates = [
        ("LIVE trading hard-block status", trading_mode != "LIVE", "ON" if trading_mode != "LIVE" else "OFF"),
        ("broker mode", True, _safe_text(os.getenv("PAPER_BROKER_BACKEND", "SIMULATED"), "SIMULATED")),
        ("live credentials configured", True, "YES" if has_live_credentials else "NO"),
        ("kill switch", not kill_switch, "ON" if kill_switch else "OFF"),
        ("max order notional", max_order_notional > 0, format_currency(max_order_notional, "$0.00")),
        ("max daily orders", max_daily_orders > 0, str(max_daily_orders)),
        ("max open positions", max_open_positions > 0, str(max_open_positions)),
        ("max daily loss", max_daily_loss > 0, format_currency(max_daily_loss, "$0.00") if max_daily_loss > 0 else "Not configured"),
        ("duplicate/idempotency protection", duplicate_protection, "ENABLED" if duplicate_protection else "UNKNOWN"),
        ("current account buying power", _as_float(latest_account.get("buying_power"), 0.0) >= 0.0, format_currency(latest_account.get("buying_power"), "$0.00")),
        ("latest broker heartbeat", latest_broker_heartbeat is not None, format_timestamp_eastern(latest_broker_heartbeat)),
        ("latest successful order lifecycle test", latest_order_test is not None, format_timestamp_eastern(latest_order_test)),
        ("latest service health result", latest_service_health is not None, format_timestamp_eastern(latest_service_health)),
        ("notification readiness", notification_ready, "ENABLED" if notification_ready else "DISABLED"),
        ("dashboard authentication enabled", dashboard_auth_enabled, "ENABLED" if dashboard_auth_enabled else "DISABLED"),
        ("HTTPS enabled", https_enabled, "ENABLED" if https_enabled else "DISABLED"),
    ]

    overall_ready = all(item[1] for item in gates)
    return {
        "gates": [
            {"name": name, "pass": passed, "value": value}
            for name, passed, value in gates
        ],
        "overall_status": "READY FOR MANUAL LIVE VALIDATION" if overall_ready else "NOT READY",
        "trading_mode": trading_mode,
        "dry_run": dry_run,
    }


def _fetch_payload_uncached(database_url: str | None):
    try:
        if _as_bool(os.getenv("LIVE_DASHBOARD_MODE", "false")):
            from dashboard_data import fetch_live_dashboard_payload

            payload = fetch_live_dashboard_payload()
        else:
            payload = fetch_dashboard_payload(database_url or os.getenv("DATABASE_URL"), database_factory=MonitoringDatabase)
    except Exception as exc:
        payload = {
            "db_connected": False,
            "latest_run": {},
            "latest_success": {},
            "latest_signal": {},
            "latest_account": {},
            "recent_runs": [],
            "recent_orders": [],
            "portfolio_history": [],
            "signal_history": [],
            "order_count_by_day": [],
            "broker_sync_error": type(exc).__name__,
            "dashboard_data_profile": (
                "live-micro-account-error"
                if _as_bool(os.getenv("LIVE_DASHBOARD_MODE", "false"))
                else "unavailable"
            ),
            "paper_tuning": {},
            "research": {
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
            },
        }
    return payload


def clear_dashboard_cache():
    if st is not None and hasattr(st, "cache_data"):
        st.cache_data.clear()


def request_dashboard_refresh(status_message="Dashboard data refreshed"):
    """Clear read-only dashboard data and immediately reload the current view."""
    clear_dashboard_cache()
    st.session_state["dashboard_last_refresh"] = datetime.now(timezone.utc).isoformat()
    st.session_state["dashboard_force_refresh"] = True
    st.session_state["dashboard_last_manual_refresh_status"] = status_message
    st.rerun()


def apply_dashboard_css(theme_name="Ocean Blue"):
    palette = build_palette(theme_name)
    st.markdown(
        f"""
        <style>
        .stApp {{
            background: {palette.page_bg};
            color: {palette.primary_text};
        }}
        .main .block-container {{
            padding-top: 0.7rem;
            padding-bottom: 1.2rem;
            max-width: 1280px;
        }}
        .dq-build-marker {{
            display: inline-flex;
            align-items: center;
            gap: 0.45rem;
            margin-bottom: 0.4rem;
            padding: 0.26rem 0.62rem;
            border-radius: 999px;
            border: 1px solid rgba(68, 163, 255, 0.36);
            background: linear-gradient(135deg, rgba(18, 32, 52, 0.96), rgba(11, 16, 28, 0.9));
            color: {palette.primary_text};
            font-size: 0.67rem;
            font-weight: 800;
            letter-spacing: 0.08rem;
            text-transform: uppercase;
            box-shadow: 0 12px 28px rgba(0, 0, 0, 0.24);
        }}
        .dq-shell-header {{
            background: linear-gradient(135deg, {palette.elevated_bg}, {palette.panel_bg});
            border: 1px solid {palette.border};
            border-radius: 18px;
            padding: 0.72rem 0.9rem;
            margin-bottom: 0.35rem;
            box-shadow: 0 12px 28px rgba(0, 0, 0, 0.32);
            position: relative;
            overflow: hidden;
        }}
        .dq-shell-header::before {{
            content: "";
            position: absolute;
            inset: 0;
            background: radial-gradient(circle at top right, {palette.accent_glow}, transparent 34%), radial-gradient(circle at bottom left, rgba(53, 230, 194, 0.10), transparent 38%);
            pointer-events: none;
        }}
        .dq-header-grid {{
            display: grid;
            grid-template-columns: minmax(0, 1fr) auto;
            gap: 0.8rem;
            align-items: center;
            position: relative;
            z-index: 1;
        }}
        .dq-header-kicker {{
            color: {palette.secondary_text};
            font-size: 0.72rem;
            letter-spacing: 0.06rem;
            font-weight: 800;
            margin-bottom: 0.15rem;
        }}
        .dq-header-title {{
            font-size: 1.25rem;
            line-height: 1.08;
            font-weight: 900;
            letter-spacing: 0.04rem;
            margin-bottom: 0.15rem;
        }}
        .dq-header-subtitle {{
            color: {palette.secondary_text};
            font-size: 0.8rem;
            letter-spacing: 0.03rem;
            margin-bottom: 0.3rem;
        }}
        .dq-header-badges {{
            display: flex;
            flex-wrap: wrap;
            gap: 0.4rem;
        }}
        .dq-chip {{
            display: inline-flex;
            align-items: center;
            gap: 0.35rem;
            border-radius: 999px;
            padding: 0.35rem 0.7rem;
            border: 1px solid transparent;
            font-size: 0.69rem;
            font-weight: 800;
            letter-spacing: 0.02rem;
        }}
        .dq-chip.neutral {{ background: rgba(138, 150, 168, 0.16); border-color: rgba(138, 150, 168, 0.28); color: {palette.neutral}; }}
        .dq-chip.healthy {{ background: rgba(33, 196, 107, 0.14); border-color: rgba(33, 196, 107, 0.34); color: {palette.positive}; }}
        .dq-chip.warning {{ background: rgba(241, 199, 91, 0.12); border-color: rgba(241, 199, 91, 0.34); color: {palette.warning}; }}
        .dq-chip.critical {{ background: rgba(255, 92, 92, 0.12); border-color: rgba(255, 92, 92, 0.34); color: {palette.critical}; }}
        .dq-header-meta {{
            display: flex;
            gap: 0.4rem;
            align-items: center;
        }}
        .dq-header-meta-row {{
            background: rgba(8, 13, 22, 0.52);
            border: 1px solid rgba(86, 121, 181, 0.18);
            border-radius: 10px;
            padding: 0.36rem 0.52rem;
            display: flex;
            justify-content: space-between;
            gap: 0.8rem;
        }}
        .dq-header-meta-label {{
            color: {palette.secondary_text};
            font-size: 0.72rem;
            letter-spacing: 0.01rem;
        }}
        .dq-header-meta-value {{
            color: {palette.primary_text};
            font-size: 0.88rem;
            font-weight: 700;
        }}
        .dq-status-bar {{
            display: flex;
            flex-wrap: wrap;
            gap: 0.35rem;
            align-items: center;
            margin-top: 0.42rem;
            margin-bottom: 0.25rem;
        }}
        .dq-header-footer {{
            margin-top: 0.4rem;
            color: {palette.secondary_text};
            font-size: 0.74rem;
            letter-spacing: 0.01rem;
        }}
        .dq-nav-bar {{
            position: sticky;
            top: 0;
            z-index: 10;
            background: {palette.panel_bg};
            border: 1px solid {palette.border};
            border-radius: 14px;
            padding: 0.35rem 0.55rem;
            margin-bottom: 0.6rem;
            backdrop-filter: blur(4px);
        }}
        div[data-testid="stSelectbox"] label p {{
            color: {palette.secondary_text};
            font-size: 0.75rem;
            letter-spacing: 0.01rem;
        }}
        .stButton > button {{
            border-radius: 9px;
            border: 1px solid {palette.border};
            background: linear-gradient(135deg, {palette.elevated_bg}, {palette.panel_bg});
            color: {palette.primary_text};
            font-size: 0.8rem;
            padding: 0.35rem 0.7rem;
        }}
        .stButton > button:hover {{
            border-color: rgba(68, 163, 255, 0.55);
        }}
        .dq-metric-card {{
            background: linear-gradient(145deg, {palette.elevated_bg}, {palette.panel_bg});
            border: 1px solid {palette.border};
            box-shadow: {palette.shadow_soft};
            border-radius: 15px;
            padding: 0.7rem 0.78rem;
            margin-bottom: 0.38rem;
            min-height: 78px;
            transition: transform 120ms ease, border-color 120ms ease, box-shadow 120ms ease;
        }}
        .dq-metric-card:hover {{
            transform: translateY(-2px);
            border-color: rgba(68, 163, 255, 0.48);
            box-shadow: 0 18px 34px rgba(0, 0, 0, 0.34);
        }}
        .dq-metric-top {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.8rem;
            margin-bottom: 0.32rem;
        }}
        .dq-metric-icon {{
            width: 30px;
            height: 30px;
            border-radius: 999px;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            background: rgba(255, 255, 255, 0.04);
            border: 1px solid rgba(255, 255, 255, 0.08);
            color: {palette.primary_text};
            font-size: 0.8rem;
            font-weight: 900;
        }}
        .dq-metric-label {{
            color: {palette.secondary_text};
            font-size: 0.75rem;
            letter-spacing: 0.01rem;
            font-weight: 800;
        }}
        .dq-metric-value {{
            color: {palette.primary_text};
            font-size: 1.12rem;
            line-height: 1.12;
            font-weight: 850;
        }}
        .dq-metric-note {{
            margin-top: 0.35rem;
            color: {palette.secondary_text};
            font-size: 0.82rem;
        }}
        .dq-panel {{
            background: linear-gradient(150deg, {palette.elevated_bg}, {palette.panel_bg});
            border: 1px solid {palette.border};
            border-radius: 14px;
            padding: 1rem 1.05rem;
            box-shadow: 0 14px 32px rgba(0, 0, 0, 0.28);
        }}
        .dq-panel-title {{
            font-size: 0.82rem;
            font-weight: 900;
            letter-spacing: 0.03rem;
        }}
        .dq-panel-subtitle {{
            margin-top: 0.35rem;
            color: {palette.secondary_text};
            font-size: 0.82rem;
        }}
        .dq-chart-frame {{
            background: linear-gradient(150deg, rgba(18, 27, 44, 0.9), rgba(12, 16, 25, 0.78));
            border: 1px solid rgba(86, 121, 181, 0.22);
            border-radius: 14px;
            padding: 0.82rem 0.92rem;
            box-shadow: 0 14px 32px rgba(0, 0, 0, 0.28);
        }}
        .dq-chart-toolbar {{
            display: flex;
            justify-content: space-between;
            align-items: flex-start;
            gap: 1rem;
            margin-bottom: 0.7rem;
        }}
        .dq-chart-badges {{
            display: flex;
            flex-wrap: wrap;
            gap: 0.4rem;
            justify-content: flex-end;
        }}
        .dq-chart-surface {{
            background: rgba(6, 10, 16, 0.3);
            border: 1px solid rgba(86, 121, 181, 0.16);
            border-radius: 16px;
            padding: 0.55rem;
        }}
        .dq-signal-panel {{
            height: 100%;
        }}
        .dq-signal-grid {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 0.65rem;
            margin-top: 0.9rem;
        }}
        .dq-signal-row {{
            background: rgba(7, 12, 19, 0.3);
            border: 1px solid rgba(86, 121, 181, 0.16);
            border-radius: 14px;
            padding: 0.7rem 0.8rem;
        }}
        .dq-signal-chip {{
            display: inline-flex;
            align-items: center;
            gap: 0.35rem;
            border-radius: 999px;
            border: 1px solid transparent;
            padding: 0.3rem 0.65rem;
            font-size: 0.72rem;
            font-weight: 900;
            letter-spacing: 0.1rem;
            text-transform: uppercase;
        }}
        .dq-signal-buy {{ background: rgba(33, 196, 107, 0.12); border-color: rgba(33, 196, 107, 0.3); color: {palette.positive}; }}
        .dq-signal-hold {{ background: rgba(138, 150, 168, 0.12); border-color: rgba(138, 150, 168, 0.3); color: {palette.neutral}; }}
        .dq-signal-sell {{ background: rgba(255, 92, 92, 0.12); border-color: rgba(255, 92, 92, 0.3); color: {palette.critical}; }}
        .dq-signal-reason {{
            margin-top: 0.8rem;
            padding: 0.78rem 0.85rem;
            border-radius: 14px;
            border: 1px solid rgba(68, 163, 255, 0.18);
            background: rgba(68, 163, 255, 0.08);
            color: {palette.primary_text};
            font-size: 0.9rem;
            line-height: 1.45;
        }}
        .dq-matrix {{
            display: grid;
            gap: 0.65rem;
        }}
        .dq-matrix-head, .dq-matrix-row {{
            display: grid;
            grid-template-columns: 1.5fr 0.8fr 1fr 0.7fr 2fr;
            gap: 0.75rem;
            align-items: stretch;
        }}
        .dq-matrix-head {{
            color: {palette.secondary_text};
            font-size: 0.7rem;
            letter-spacing: 0.14rem;
            text-transform: uppercase;
            padding: 0 0.35rem;
        }}
        .dq-matrix-row {{
            background: rgba(8, 13, 22, 0.46);
            border: 1px solid rgba(86, 121, 181, 0.18);
            border-radius: 16px;
            padding: 0.85rem 0.9rem;
        }}
        .dq-matrix-cell {{
            color: {palette.primary_text};
            font-size: 0.92rem;
            line-height: 1.4;
        }}
        .dq-risk-status {{
            display: inline-flex;
            align-items: center;
            justify-content: center;
            padding: 0.24rem 0.62rem;
            border-radius: 999px;
            font-size: 0.72rem;
            font-weight: 900;
            letter-spacing: 0.08rem;
            text-transform: uppercase;
            border: 1px solid transparent;
        }}
        .dq-risk-armed {{ background: rgba(33, 196, 107, 0.14); border-color: rgba(33, 196, 107, 0.3); color: {palette.positive}; }}
        .dq-risk-active {{ background: rgba(68, 163, 255, 0.14); border-color: rgba(68, 163, 255, 0.3); color: {palette.accent_glow}; }}
        .dq-risk-triggered {{ background: rgba(255, 92, 92, 0.14); border-color: rgba(255, 92, 92, 0.3); color: {palette.critical}; }}
        .dq-risk-warning {{ background: rgba(241, 199, 91, 0.14); border-color: rgba(241, 199, 91, 0.3); color: {palette.warning}; }}
        .dq-risk-unavailable {{ background: rgba(138, 150, 168, 0.12); border-color: rgba(138, 150, 168, 0.28); color: {palette.neutral}; }}
        .dq-ops-map {{
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 0.9rem;
        }}
        .dq-ops-node {{
            position: relative;
            background: linear-gradient(150deg, rgba(18, 27, 44, 0.88), rgba(12, 16, 25, 0.78));
            border: 1px solid rgba(86, 121, 181, 0.22);
            border-radius: 18px;
            padding: 0.95rem 1rem;
            min-height: 112px;
            box-shadow: 0 12px 28px rgba(0, 0, 0, 0.24);
        }}
        .dq-ops-node::after {{
            content: "";
            position: absolute;
            top: 50%;
            right: -0.45rem;
            width: 0.9rem;
            height: 2px;
            background: rgba(86, 121, 181, 0.42);
        }}
        .dq-ops-node.last::after {{ display: none; }}
        .dq-ops-node-title {{
            color: {palette.primary_text};
            font-size: 0.94rem;
            font-weight: 850;
            margin-bottom: 0.4rem;
        }}
        .dq-ops-node-meta {{
            color: {palette.secondary_text};
            font-size: 0.82rem;
            line-height: 1.4;
        }}
        .dq-ops-node-status {{
            margin-top: 0.7rem;
        }}
        .dq-narrative-grid {{
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 0.75rem;
        }}
        .dq-narrative-card {{
            background: linear-gradient(150deg, rgba(18, 27, 44, 0.88), rgba(12, 16, 25, 0.78));
            border: 1px solid rgba(86, 121, 181, 0.22);
            border-radius: 18px;
            padding: 0.95rem 1rem;
            min-height: 116px;
        }}
        .dq-narrative-card .dq-metric-value {{
            font-size: 1.2rem;
        }}
        .dq-compact-strip {{
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 0.5rem;
            margin: 0.45rem 0 0.75rem;
        }}
        .dq-command-header {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 1rem;
            margin: 0.25rem 0 0.55rem;
        }}
        .dq-command-subtitle {{
            color: {palette.secondary_text};
            font-size: 0.76rem;
            margin-top: 0.15rem;
        }}
        .dq-command-count {{
            color: {palette.primary_text};
            background: {palette.panel_bg};
            border: 1px solid {palette.border};
            border-radius: 999px;
            padding: 0.34rem 0.68rem;
            font-size: 0.72rem;
            font-weight: 800;
            white-space: nowrap;
        }}
        .dq-engine-grid {{
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            gap: 0.55rem;
            margin: 0 0 0.7rem;
        }}
        .dq-engine-card {{
            display: grid;
            grid-template-columns: 1fr auto;
            align-items: center;
            gap: 0.1rem 0.65rem;
            background: linear-gradient(145deg, {palette.elevated_bg}, {palette.panel_bg});
            border: 1px solid {palette.border};
            border-radius: 13px;
            padding: 0.58rem 0.7rem;
        }}
        .dq-engine-name {{
            color: {palette.primary_text};
            font-size: 0.86rem;
            font-weight: 850;
        }}
        .dq-engine-state {{
            font-size: 0.67rem;
            font-weight: 900;
            letter-spacing: 0.035rem;
        }}
        .dq-engine-state.on {{ color: {palette.positive}; }}
        .dq-engine-state.off {{ color: {palette.warning}; }}
        .dq-engine-market {{
            grid-column: 1 / -1;
            color: {palette.secondary_text};
            font-size: 0.7rem;
        }}
        .dq-activity-line {{
            color: {palette.secondary_text};
            background: {palette.panel_bg};
            border-left: 3px solid {palette.positive};
            border-radius: 8px;
            padding: 0.5rem 0.68rem;
            margin: 0.5rem 0 0.7rem;
            font-size: 0.76rem;
            line-height: 1.35;
        }}
        .dq-activity-line strong {{ color: {palette.primary_text}; }}
        .dq-compact-status {{
            background: {palette.panel_bg};
            border: 1px solid {palette.border};
            border-radius: 12px;
            padding: 0.55rem 0.65rem;
            min-width: 0;
        }}
        .dq-compact-status-label {{
            color: {palette.secondary_text};
            font-size: 0.65rem;
            font-weight: 800;
            letter-spacing: 0.04rem;
            text-transform: uppercase;
        }}
        .dq-compact-status-value {{
            color: {palette.primary_text};
            font-size: 0.82rem;
            font-weight: 800;
            margin-top: 0.12rem;
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
        }}
        .dq-decision-card {{
            background: linear-gradient(145deg, {palette.elevated_bg}, {palette.panel_bg});
            border: 1px solid {palette.border};
            border-radius: 16px;
            padding: 0.85rem 0.95rem;
            margin: 0.35rem 0 0.7rem;
        }}
        .dq-source-ribbon {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 0.8rem;
            margin: 0.35rem 0 0.7rem;
            padding: 0.58rem 0.75rem;
            border-radius: 12px;
            background: linear-gradient(90deg, rgba(53, 230, 194, 0.11), {palette.accent_glow});
            border: 1px solid {palette.border};
            color: {palette.primary_text};
            font-size: 0.78rem;
        }}
        .dq-source-ribbon strong {{ color: {palette.positive}; }}
        .dq-section-heading {{
            display: flex;
            justify-content: space-between;
            align-items: end;
            gap: 0.8rem;
            margin: 0.85rem 0 0.4rem;
        }}
        .dq-section-heading-title {{
            color: {palette.primary_text};
            font-size: 0.88rem;
            font-weight: 900;
            letter-spacing: 0.04rem;
            text-transform: uppercase;
        }}
        .dq-section-heading-note {{ color: {palette.secondary_text}; font-size: 0.74rem; }}
        .dq-short-alert {{
            border-radius: 12px;
            border: 1px solid rgba(255, 95, 143, 0.46);
            background: rgba(255, 95, 143, 0.10);
            color: #ffdbe7;
            padding: 0.62rem 0.75rem;
            margin-bottom: 0.65rem;
            font-size: 0.82rem;
        }}
        .dq-decision-grid {{
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 0.45rem;
            margin-top: 0.5rem;
        }}
        .dq-decision-value {{
            color: {palette.primary_text};
            font-size: 1rem;
            font-weight: 850;
        }}
        .dq-decision-outcome {{
            margin-top: 0.55rem;
            padding-top: 0.5rem;
            border-top: 1px solid rgba(86, 121, 181, 0.18);
            color: {palette.secondary_text};
            font-size: 0.8rem;
            line-height: 1.35;
        }}
        div[data-testid="stDataFrame"] {{
            border: 1px solid {palette.border};
            border-radius: 14px;
            overflow: hidden;
            box-shadow: {palette.shadow_soft};
        }}
        .dq-empty-state {{
            border-radius: 14px;
            padding: 0.9rem;
            border: 1px dashed {palette.border};
            color: {palette.secondary_text};
            background: rgba(6, 11, 20, 0.25);
        }}
        .dq-logo {{
            font-size: 1.1rem;
            letter-spacing: 0.28rem;
            font-weight: 800;
            color: {palette.positive};
            margin-bottom: 0.3rem;
            text-transform: uppercase;
            text-shadow: 0 0 14px {palette.accent_glow};
        }}
        .dq-subtitle {{
            color: {palette.secondary_text};
            margin-top: -0.4rem;
            margin-bottom: 0.8rem;
            font-size: 0.82rem;
            letter-spacing: 0.12rem;
        }}
        .dq-theme-badge {{
            display: inline-block;
            border-radius: 999px;
            padding: 0.26rem 0.68rem;
            background: rgba(255, 255, 255, 0.05);
            border: 1px solid {palette.border};
            color: {palette.primary_text};
            font-weight: 600;
            font-size: 0.72rem;
        }}
        .dq-ticker {{
            position: relative;
            overflow: hidden;
            border-radius: 12px;
            border: 1px solid {palette.border};
            background: {palette.panel_bg};
            margin-bottom: 0.85rem;
            padding: 0.45rem 0;
        }}
        .dq-ticker-track {{
            display: inline-flex;
            gap: 1.8rem;
            align-items: center;
            padding-left: 1rem;
            white-space: nowrap;
            animation: dqTickerMove 22s linear infinite;
        }}
        .dq-ticker-item {{
            color: {palette.primary_text};
            font-size: 0.82rem;
            letter-spacing: 0.01rem;
        }}
        .dq-ticker-label {{
            color: {palette.secondary_text};
            margin-right: 0.25rem;
        }}
        .dq-card {{
            background: {palette.elevated_bg};
            border: 1px solid {palette.border};
            box-shadow: 0 8px 24px rgba(0, 0, 0, 0.22);
            border-radius: 16px;
            padding: 0.95rem 1.05rem;
            margin-bottom: 0.75rem;
            animation: dqFadeIn 0.32s ease-in;
        }}
        .dq-hero {{
            position: relative;
            overflow: hidden;
            background: linear-gradient(135deg, rgba(18, 34, 56, 0.62), rgba(8, 16, 30, 0.38));
        }}
        .dq-hero::after {{
            content: "";
            position: absolute;
            inset: 0;
            background-image: linear-gradient(to right, {palette.border} 1px, transparent 1px), linear-gradient(to bottom, {palette.border} 1px, transparent 1px);
            background-size: 30px 30px;
            opacity: 0.35;
            pointer-events: none;
        }}
        .dq-hero-value {{
            font-size: 2.05rem;
            font-weight: 800;
            margin-top: 0.3rem;
            color: {palette.primary_text};
        }}
        .dq-label {{
            color: {palette.secondary_text};
            font-size: 0.8rem;
            letter-spacing: 0.06rem;
            text-transform: uppercase;
        }}
        .dq-value {{
            color: {palette.primary_text};
            font-size: 1.06rem;
            font-weight: 650;
        }}
        .dq-badge {{
            display: inline-block;
            border-radius: 999px;
            padding: 0.35rem 0.7rem;
            background: rgba(33, 196, 107, 0.22);
            border: 1px solid rgba(33, 196, 107, 0.48);
            color: {palette.positive};
            font-weight: 700;
        }}
        .dq-pulse {{
            width: 10px;
            height: 10px;
            border-radius: 50%;
            display: inline-block;
            margin-right: 0.4rem;
            animation: dqPulse 1.8s infinite;
        }}
        .dq-badge-neutral {{
            background: rgba(138, 150, 168, 0.22);
            border-color: rgba(138, 150, 168, 0.55);
            color: {palette.neutral};
        }}
        .dq-orb {{
            width: 114px;
            height: 114px;
            border-radius: 999px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-weight: 800;
            font-size: 1.1rem;
            margin: 0 auto;
            box-shadow: inset 0 0 30px rgba(255, 255, 255, 0.08), 0 0 20px rgba(0, 0, 0, 0.3);
        }}
        .dq-market-indicator {{
            width: 10px;
            height: 10px;
            border-radius: 999px;
            display: inline-block;
            margin-right: 0.45rem;
        }}
        .dq-market-open {{
            background: {palette.positive};
            animation: dqPulse 1.7s infinite;
        }}
        .dq-market-closed {{
            background: {palette.neutral};
        }}
        .dq-alert {{
            border-radius: 12px;
            border: 1px solid rgba(255, 92, 92, 0.6);
            background: rgba(255, 92, 92, 0.12);
            padding: 0.7rem 0.85rem;
            margin-bottom: 0.8rem;
            color: #ffd2d2;
        }}
        .dq-skeleton {{
            border-radius: 10px;
            height: 54px;
            margin-bottom: 0.55rem;
            background: linear-gradient(90deg, rgba(255,255,255,0.06), rgba(255,255,255,0.12), rgba(255,255,255,0.06));
            background-size: 200% 100%;
            animation: dqShimmer 1.3s linear infinite;
        }}
        .dq-timeline-item {{
            border-left: 2px solid {palette.border};
            padding-left: 0.7rem;
            margin-bottom: 0.7rem;
        }}
        .dq-alert-pill {{
            display: inline-block;
            border-radius: 999px;
            padding: 0.14rem 0.58rem;
            margin-right: 0.35rem;
            font-size: 0.72rem;
            border: 1px solid rgba(255, 255, 255, 0.18);
        }}
        [data-testid="stDataFrame"], .stTable {{
            overflow-x: auto !important;
        }}
        @media (max-width: 768px) {{
            .main .block-container {{
                padding-left: 0.6rem;
                padding-right: 0.6rem;
            }}
            .dq-hero-value {{
                font-size: 1.6rem;
            }}
            .dq-orb {{
                width: 96px;
                height: 96px;
                font-size: 0.95rem;
            }}
            .dq-header-grid,
            .dq-ops-map,
            .dq-narrative-grid,
            .dq-matrix-head,
            .dq-matrix-row,
            .dq-signal-grid,
            .dq-status-bar,
            .dq-compact-strip,
            .dq-engine-grid,
            .dq-decision-grid {{
                grid-template-columns: 1fr;
            }}
            .dq-command-header {{ align-items: flex-start; }}
            .dq-header-meta {{ display: none; }}
        }}
        @keyframes dqPulse {{
            0% {{ box-shadow: 0 0 0 0 rgba(33, 196, 107, 0.58); }}
            70% {{ box-shadow: 0 0 0 10px rgba(33, 196, 107, 0); }}
            100% {{ box-shadow: 0 0 0 0 rgba(33, 196, 107, 0); }}
        }}
        @keyframes dqFadeIn {{
            from {{ opacity: 0.0; transform: translateY(4px); }}
            to {{ opacity: 1.0; transform: translateY(0px); }}
        }}
        @keyframes dqShimmer {{
            0% {{ background-position: 200% 0; }}
            100% {{ background-position: -200% 0; }}
        }}
        @keyframes dqTickerMove {{
            0% {{ transform: translateX(0); }}
            100% {{ transform: translateX(-35%); }}
        }}

        /* v4 Studio desk: intentionally replaces the previous glass-card shell. */
        html, body, [class*="css"] {{
            font-family: Inter, ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        }}
        .stApp {{
            background: #0a0b0d;
            background-image: linear-gradient(rgba(255,255,255,0.014) 1px, transparent 1px);
            background-size: 100% 42px;
        }}
        [data-testid="stSidebar"], [data-testid="collapsedControl"] {{ display: none !important; }}
        [data-testid="stHeader"] {{ display: none !important; }}
        .main .block-container {{
            max-width: 1380px;
            padding: 0.65rem 1.25rem 2.5rem;
        }}
        [data-testid="stMainBlockContainer"] {{
            max-width: 1380px;
            padding-top: 0.65rem;
            padding-bottom: 2.5rem;
        }}
        .dq-shell-header {{
            background: #121417;
            border: 1px solid rgba(245, 247, 242, 0.09);
            border-radius: 12px;
            padding: 0;
            margin: 0 0 0.35rem;
            box-shadow: none;
            overflow: hidden;
        }}
        .dq-shell-header::before {{ display: none; }}
        .dq-desk-topline {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 1rem;
            padding: 0.78rem 0.9rem;
            border-bottom: 1px solid rgba(245, 247, 242, 0.08);
        }}
        .dq-brand-lockup {{ display: flex; align-items: center; gap: 0.65rem; }}
        .dq-brand-mark {{
            display: grid;
            place-items: center;
            width: 34px;
            height: 34px;
            border-radius: 8px;
            background: #b6f542;
            color: #0a0b0d;
            font-size: 0.72rem;
            font-weight: 950;
            letter-spacing: -0.02rem;
        }}
        .dq-brand-name {{
            display: block;
            color: #f4f6f1;
            font-size: 0.9rem;
            font-weight: 850;
            letter-spacing: -0.01rem;
        }}
        .dq-brand-mode {{
            display: block;
            color: #747b86;
            font-size: 0.66rem;
            margin-top: 0.05rem;
            text-transform: uppercase;
            letter-spacing: 0.075rem;
        }}
        .dq-desk-statuses {{ display: flex; align-items: center; gap: 0.45rem; }}
        .dq-desk-pill {{
            display: inline-flex;
            align-items: center;
            gap: 0.35rem;
            padding: 0.28rem 0.5rem;
            border: 1px solid rgba(245, 247, 242, 0.09);
            border-radius: 6px;
            color: #9aa1ac;
            font-size: 0.63rem;
            font-weight: 800;
            letter-spacing: 0.045rem;
            text-decoration: none;
        }}
        .dq-desk-pill i, .dq-engine-state i {{
            width: 6px;
            height: 6px;
            border-radius: 50%;
            display: inline-block;
            background: #747b86;
        }}
        .dq-desk-pill.live i, .dq-engine-state.on i {{ background: #b6f542; box-shadow: 0 0 0 3px rgba(182,245,66,0.1); }}
        .dq-desk-pill.idle i, .dq-engine-state.off i {{ background: #ffca58; }}
        .dq-desk-clock {{
            color: #f4f6f1;
            font-variant-numeric: tabular-nums;
            font-size: 0.72rem;
            font-weight: 750;
            padding-left: 0.25rem;
        }}
        .dq-desk-hero {{
            display: grid;
            grid-template-columns: minmax(260px, 1.1fr) minmax(420px, 1fr);
            align-items: end;
            gap: 2rem;
            padding: 1.15rem 1.35rem 1.05rem;
            background: linear-gradient(105deg, #16191c 0%, #121417 68%);
        }}
        .dq-eyebrow {{
            color: #747b86;
            font-size: 0.64rem;
            font-weight: 850;
            letter-spacing: 0.12rem;
        }}
        .dq-equity-value {{
            color: #f4f6f1;
            font-size: clamp(2rem, 4vw, 2.85rem);
            line-height: 1;
            font-weight: 760;
            letter-spacing: -0.13rem;
            margin: 0.45rem 0 0.5rem;
            font-variant-numeric: tabular-nums;
        }}
        .dq-equity-change {{ font-size: 0.78rem; font-weight: 800; }}
        .dq-equity-change.positive {{ color: #b6f542; }}
        .dq-equity-change.negative {{ color: #ff5d73; }}
        .dq-equity-change.flat {{ color: #9aa1ac; }}
        .dq-hero-facts {{
            display: grid;
            grid-template-columns: repeat(3, minmax(0, 1fr));
            border-top: 1px solid rgba(245,247,242,0.09);
        }}
        .dq-hero-facts > div {{ padding: 0.7rem 0.8rem 0 0; min-width: 0; }}
        .dq-hero-facts span {{
            display: block;
            color: #747b86;
            font-size: 0.63rem;
            text-transform: uppercase;
            letter-spacing: 0.055rem;
        }}
        .dq-hero-facts strong {{
            display: block;
            color: #f4f6f1;
            margin-top: 0.3rem;
            font-size: 0.85rem;
            font-weight: 760;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }}
        .dq-refresh-note {{ color: #747b86; font-size: 0.65rem; padding: 0.4rem 0.1rem; }}
        .st-key-dashboard_page_selector {{ width: 100% !important; }}
        div[data-testid="stElementContainer"]:has(div[data-testid="stRadio"]) {{ width: 100% !important; }}
        div[data-testid="stRadio"] {{ width: 100% !important; margin: 0.2rem 0 0.85rem; }}
        div[data-testid="stRadio"] > div {{ width: 100% !important; }}
        div[data-testid="stRadio"] > label {{ display: none; }}
        div[role="radiogroup"] {{
            display: flex;
            width: 100% !important;
            gap: 0.25rem;
            padding: 0.28rem;
            background: #121417;
            border: 1px solid rgba(245,247,242,0.09);
            border-radius: 9px;
        }}
        div[role="radiogroup"] label {{
            flex: 1;
            justify-content: center;
            min-height: 34px;
            padding: 0.25rem 0.55rem;
            border-radius: 6px;
        }}
        div[role="radiogroup"] label:has(input:checked) {{ background: #25292e; }}
        div[role="radiogroup"] label p {{ color: #a9b0bb !important; font-size: 0.73rem !important; font-weight: 750; }}
        div[role="radiogroup"] label p {{ white-space: nowrap; }}
        div[role="radiogroup"] label:has(input:checked) p {{ color: #f4f6f1 !important; }}
        div[role="radiogroup"] [data-testid="stMarkdownContainer"] {{ margin: 0; }}
        label[data-testid="stRadioOption"] > div > div > div:first-child {{ display: none !important; }}
        .stButton > button {{
            width: 100%;
            border-radius: 7px;
            border: 1px solid rgba(245,247,242,0.11);
            background: #17191d;
            color: #c9ced6;
            box-shadow: none;
        }}
        .stButton > button:hover {{ border-color: rgba(182,245,66,0.48); color: #f4f6f1; }}
        .dq-section-intro {{
            display: flex;
            align-items: end;
            justify-content: space-between;
            gap: 1rem;
            margin: 1.15rem 0 0.55rem;
            padding-bottom: 0.5rem;
            border-bottom: 1px solid rgba(245,247,242,0.07);
        }}
        .dq-section-intro > div {{ display: flex; align-items: center; gap: 0.7rem; }}
        .dq-section-index {{
            display: grid;
            place-items: center;
            width: 28px;
            height: 28px;
            border-radius: 7px;
            background: #1b1e22;
            color: #b6f542;
            font-size: 0.63rem;
            font-weight: 900;
            font-variant-numeric: tabular-nums;
        }}
        .dq-section-title {{ color: #f4f6f1; font-size: 0.9rem; font-weight: 820; letter-spacing: -0.01rem; }}
        .dq-section-copy {{ color: #747b86; font-size: 0.68rem; margin-top: 0.06rem; }}
        .dq-count-badge {{
            min-width: 26px;
            padding: 0.18rem 0.42rem;
            border-radius: 999px;
            background: #1b1e22;
            color: #a9b0bb;
            text-align: center;
            font-size: 0.65rem;
            font-weight: 850;
        }}
        .dq-engine-grid {{ grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.55rem; margin: 0 0 0.45rem; }}
        .dq-engine-card {{
            display: grid;
            grid-template-columns: auto 1fr auto;
            align-items: center;
            gap: 0.7rem;
            min-height: 68px;
            padding: 0.72rem;
            background: #121417;
            border: 1px solid rgba(245,247,242,0.09);
            border-radius: 9px;
        }}
        .dq-engine-symbol {{
            display: grid;
            place-items: center;
            width: 34px;
            height: 34px;
            border-radius: 8px;
            background: #1d2024;
            color: #b6f542;
            font-size: 0.64rem;
            font-weight: 900;
        }}
        .dq-engine-name {{ color: #f4f6f1; font-size: 0.8rem; font-weight: 820; }}
        .dq-engine-market {{ color: #747b86; font-size: 0.66rem; margin-top: 0.12rem; }}
        .dq-engine-state {{ display: flex; align-items: center; gap: 0.35rem; font-size: 0.65rem; font-weight: 820; }}
        .dq-engine-state.on {{ color: #b6f542; }}
        .dq-engine-state.off {{ color: #ffca58; }}
        .dq-metric-card {{
            position: relative;
            min-height: 98px;
            padding: 0.82rem 0.85rem 0.72rem;
            margin-bottom: 0.35rem;
            background: #121417;
            border: 1px solid rgba(245,247,242,0.09);
            border-radius: 9px;
            box-shadow: none;
            overflow: hidden;
        }}
        .dq-metric-card:hover {{ transform: none; border-color: rgba(245,247,242,0.16); box-shadow: none; }}
        .dq-metric-label {{ color: #747b86; font-size: 0.67rem; font-weight: 760; letter-spacing: 0.01rem; }}
        .dq-metric-value {{ margin-top: 0.5rem; font-size: 1.38rem; font-weight: 760; letter-spacing: -0.035rem; font-variant-numeric: tabular-nums; }}
        .dq-metric-rule {{ position: absolute; left: 0; bottom: 0; width: 100%; height: 2px; opacity: 0.72; }}
        .dq-activity-line {{
            display: flex;
            flex-wrap: wrap;
            gap: 0.35rem;
            margin: 1rem 0 0;
            padding: 0.62rem 0.72rem;
            background: transparent;
            border: 1px solid rgba(245,247,242,0.07);
            border-left: 1px solid rgba(245,247,242,0.07);
            border-radius: 8px;
            color: #747b86;
            font-size: 0.68rem;
        }}
        .dq-activity-line span {{ color: #9aa1ac; font-weight: 760; }}
        .dq-activity-line strong {{ color: #f4f6f1; }}
        div[data-testid="stDataFrame"] {{
            border: 1px solid rgba(245,247,242,0.09);
            border-radius: 9px;
            overflow: hidden;
            box-shadow: none;
            background: #121417;
        }}
        .dq-empty-state {{
            min-height: 84px;
            display: grid;
            place-items: center;
            border-radius: 9px;
            border: 1px dashed rgba(245,247,242,0.12);
            background: #0f1113;
            color: #747b86;
            font-size: 0.74rem;
        }}
        .dq-short-alert, .dq-alert {{ border-radius: 8px; box-shadow: none; }}
        .dq-panel, .dq-chart-frame, .dq-card, .dq-narrative-card, .dq-ops-node, .dq-matrix-row {{
            background: #121417;
            border-color: rgba(245,247,242,0.09);
            border-radius: 9px;
            box-shadow: none;
        }}
        .dq-section-tag {{ color: #b6f542; }}
        .dq-mobile-app {{ max-width: 620px; margin: 0 auto; padding-bottom: 5.5rem; }}
        .dq-mobile-topbar {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.75rem;
            margin: 0 0 0.7rem;
            padding: 0.7rem 0.75rem;
            background: #121417;
            border: 1px solid rgba(245,247,242,0.09);
            border-radius: 12px;
        }}
        .dq-mobile-brand {{ display: flex; align-items: center; gap: 0.58rem; }}
        .dq-mobile-brand .dq-brand-mark {{ width: 32px; height: 32px; }}
        .dq-mobile-title {{ color: #f4f6f1; font-size: 0.84rem; font-weight: 850; }}
        .dq-mobile-subtitle {{ color: #747b86; font-size: 0.61rem; margin-top: 0.05rem; }}
        .dq-mobile-live {{ display: flex; align-items: center; gap: 0.35rem; color: #b6f542; font-size: 0.65rem; font-weight: 850; }}
        .dq-mobile-live i {{ width: 7px; height: 7px; border-radius: 50%; background: #b6f542; box-shadow: 0 0 0 3px rgba(182,245,66,0.1); }}
        .dq-mobile-live.off {{ color: #ffca58; }}
        .dq-mobile-live.off i {{ background: #ffca58; box-shadow: 0 0 0 3px rgba(255,202,88,0.1); }}
        .dq-mobile-balance {{
            padding: 1rem;
            margin-bottom: 0.65rem;
            border-radius: 14px;
            background: linear-gradient(145deg, #181c1f, #101214);
            border: 1px solid rgba(245,247,242,0.09);
        }}
        .dq-mobile-kicker {{ color: #747b86; font-size: 0.63rem; font-weight: 850; letter-spacing: 0.09rem; text-transform: uppercase; }}
        .dq-mobile-pl {{ color: #f4f6f1; font-size: 2.15rem; line-height: 1; font-weight: 780; letter-spacing: -0.08rem; margin: 0.58rem 0 0.45rem; }}
        .dq-mobile-pl.positive {{ color: #b6f542; }}
        .dq-mobile-pl.negative {{ color: #ff5d73; }}
        .dq-mobile-caption {{ color: #747b86; font-size: 0.67rem; line-height: 1.4; }}
        .dq-mobile-stat-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.48rem; margin-bottom: 0.75rem; }}
        .dq-mobile-stat {{ padding: 0.72rem; border-radius: 10px; background: #121417; border: 1px solid rgba(245,247,242,0.08); }}
        .dq-mobile-stat span {{ display: block; color: #747b86; font-size: 0.61rem; text-transform: uppercase; letter-spacing: 0.05rem; }}
        .dq-mobile-stat strong {{ display: block; color: #f4f6f1; font-size: 0.92rem; margin-top: 0.3rem; font-weight: 780; overflow: hidden; text-overflow: ellipsis; }}
        .dq-mobile-engine-row {{ display: grid; grid-template-columns: minmax(0, 1fr); gap: 0.4rem; margin: 0.65rem 0 0.75rem; }}
        .dq-mobile-engine {{ padding: 0.58rem 0.48rem; text-align: center; border-radius: 9px; background: #121417; border: 1px solid rgba(245,247,242,0.08); }}
        .dq-mobile-engine span {{ display: block; color: #747b86; font-size: 0.6rem; }}
        .dq-mobile-engine strong {{ display: block; margin-top: 0.22rem; font-size: 0.68rem; color: #b6f542; }}
        .dq-mobile-engine strong.off {{ color: #ffca58; }}
        .dq-mobile-section {{ display: flex; align-items: center; justify-content: space-between; margin: 0.9rem 0 0.42rem; color: #f4f6f1; font-size: 0.76rem; font-weight: 850; }}
        .dq-mobile-section span {{ color: #747b86; font-size: 0.62rem; font-weight: 700; }}
        .dq-mobile-card {{ padding: 0.72rem 0.78rem; margin-bottom: 0.42rem; border-radius: 10px; background: #121417; border: 1px solid rgba(245,247,242,0.08); }}
        .dq-mobile-card-top {{ display: flex; align-items: center; justify-content: space-between; gap: 0.6rem; }}
        .dq-mobile-symbol {{ color: #f4f6f1; font-size: 0.87rem; font-weight: 880; }}
        .dq-mobile-tag {{ padding: 0.18rem 0.4rem; border-radius: 5px; background: #1e2226; color: #a9b0bb; font-size: 0.58rem; font-weight: 800; }}
        .dq-mobile-card-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 0.5rem; margin-top: 0.62rem; }}
        .dq-mobile-card-grid span {{ display: block; color: #747b86; font-size: 0.57rem; text-transform: uppercase; }}
        .dq-mobile-card-grid strong {{ display: block; color: #d7dbe0; font-size: 0.7rem; margin-top: 0.18rem; overflow: hidden; text-overflow: ellipsis; }}
        .dq-mobile-card-grid strong.positive {{ color: #b6f542; }}
        .dq-mobile-card-grid strong.negative {{ color: #ff5d73; }}
        .dq-mobile-back {{ display: block; color: #747b86; font-size: 0.65rem; text-align: center; margin-top: 1.2rem; }}
        .dq-mobile-back a {{ color: #a9b0bb; text-decoration: none; }}
        .dq-mobile-install {{ color: #747b86; font-size: 0.62rem; text-align: center; line-height: 1.4; margin: 0.8rem 0; }}
        @media (max-width: 768px) {{
            .main .block-container {{ padding: 0.55rem 0.65rem 1.5rem; }}
            [data-testid="stMainBlockContainer"] {{ padding: 0.55rem 0.65rem 1.5rem; }}
            .dq-desk-topline {{ align-items: flex-start; }}
            .dq-desk-statuses {{ flex-wrap: wrap; justify-content: flex-end; }}
            .dq-desk-clock {{ display: none; }}
            .dq-desk-hero {{ grid-template-columns: 1fr; gap: 1rem; padding: 1.1rem; }}
            .dq-equity-value {{ font-size: 2.35rem; }}
            .dq-hero-facts {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
            .dq-hero-facts > div:last-child {{ display: none; }}
            div[role="radiogroup"] {{ overflow-x: hidden; justify-content: stretch; }}
            div[role="radiogroup"] label {{ flex: 1 1 0; min-width: 0; }}
            .dq-engine-grid {{ grid-template-columns: 1fr; }}
            .dq-section-copy {{ display: none; }}
            .dq-mobile-app {{ padding-bottom: 4rem; }}
        }}

        /* v5 Ocean Blue: unified desktop and mobile visual system. */
        :root {{
            --dq-bg: #050b18;
            --dq-surface: #0b1629;
            --dq-surface-2: #101f37;
            --dq-surface-3: #142845;
            --dq-line: rgba(96, 165, 250, 0.18);
            --dq-line-strong: rgba(96, 165, 250, 0.38);
            --dq-blue: #3b82f6;
            --dq-blue-bright: #60a5fa;
            --dq-cyan: #22d3ee;
            --dq-text: #f8fbff;
            --dq-muted: #8fa9c7;
            --dq-green: #34d399;
            --dq-red: #fb7185;
            --dq-amber: #fbbf24;
        }}
        html, body, [class*="css"] {{
            font-family: Inter, ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
        }}
        .stApp {{
            color: var(--dq-text);
            background:
                radial-gradient(circle at 8% -10%, rgba(37, 99, 235, 0.26), transparent 32%),
                radial-gradient(circle at 92% 8%, rgba(6, 182, 212, 0.12), transparent 27%),
                linear-gradient(180deg, #07101f 0%, var(--dq-bg) 52%, #030711 100%);
            background-attachment: fixed;
        }}
        .stApp::before {{
            content: "";
            position: fixed;
            inset: 0;
            pointer-events: none;
            opacity: 0.28;
            background-image:
                linear-gradient(rgba(96,165,250,0.035) 1px, transparent 1px),
                linear-gradient(90deg, rgba(96,165,250,0.035) 1px, transparent 1px);
            background-size: 48px 48px;
            mask-image: linear-gradient(to bottom, black, transparent 72%);
        }}
        .main .block-container, [data-testid="stMainBlockContainer"] {{
            position: relative;
            max-width: 1420px;
            padding: 1rem 1.4rem 3rem;
        }}
        .dq-shell-header {{
            border: 1px solid var(--dq-line);
            border-radius: 20px;
            background: linear-gradient(135deg, rgba(16,31,55,0.98), rgba(8,19,37,0.98));
            box-shadow: 0 28px 80px rgba(0,0,0,0.36), inset 0 1px 0 rgba(255,255,255,0.04);
        }}
        .dq-shell-header::before {{
            display: block;
            background:
                radial-gradient(circle at 82% 35%, rgba(59,130,246,0.22), transparent 28%),
                linear-gradient(90deg, transparent, rgba(34,211,238,0.035));
        }}
        .dq-desk-topline {{
            position: relative;
            z-index: 1;
            padding: 0.9rem 1.05rem;
            border-bottom: 1px solid var(--dq-line);
            background: rgba(4,12,25,0.28);
        }}
        .dq-brand-mark {{
            width: 38px;
            height: 38px;
            border-radius: 11px;
            color: white;
            background: linear-gradient(145deg, var(--dq-blue-bright), #2563eb 60%, #1d4ed8);
            box-shadow: 0 10px 28px rgba(37,99,235,0.35), inset 0 1px 0 rgba(255,255,255,0.25);
        }}
        .dq-brand-name {{ color: var(--dq-text); font-size: 0.98rem; }}
        .dq-brand-mode {{ color: var(--dq-muted); }}
        .dq-desk-statuses {{ gap: 0.5rem; }}
        .dq-desk-pill {{
            padding: 0.35rem 0.62rem;
            color: #b7c9de;
            border-color: var(--dq-line);
            background: rgba(9,22,41,0.75);
            border-radius: 999px;
        }}
        .dq-desk-pill:hover {{ border-color: var(--dq-line-strong); color: white; }}
        .dq-desk-pill.live {{ color: #a7f3d0; border-color: rgba(52,211,153,0.28); background: rgba(16,185,129,0.08); }}
        .dq-desk-pill.live i, .dq-engine-state.on i {{ background: var(--dq-green); box-shadow: 0 0 0 4px rgba(52,211,153,0.1); }}
        .dq-desk-pill.idle {{ color: #fde68a; border-color: rgba(251,191,36,0.24); background: rgba(251,191,36,0.06); }}
        .dq-desk-pill.idle i, .dq-engine-state.off i {{ background: var(--dq-amber); }}
        .dq-desk-clock {{ color: #cfe3fa; }}
        .dq-desk-hero {{
            position: relative;
            z-index: 1;
            min-height: 180px;
            padding: 1.55rem 1.65rem 1.4rem;
            background: linear-gradient(115deg, rgba(12,29,53,0.72), rgba(15,40,72,0.4));
        }}
        .dq-eyebrow {{ color: var(--dq-blue-bright); }}
        .dq-equity-value {{
            color: white;
            font-size: clamp(2.35rem, 4vw, 3.35rem);
            font-weight: 780;
            text-shadow: 0 8px 30px rgba(59,130,246,0.22);
        }}
        .dq-equity-change.positive {{ color: var(--dq-green); }}
        .dq-equity-change.negative {{ color: var(--dq-red); }}
        .dq-equity-change.flat {{ color: var(--dq-muted); }}
        .dq-hero-facts {{
            border: 1px solid var(--dq-line);
            border-radius: 14px;
            background: rgba(5,14,28,0.44);
            overflow: hidden;
        }}
        .dq-hero-facts > div {{ padding: 0.85rem 0.9rem; border-right: 1px solid var(--dq-line); }}
        .dq-hero-facts > div:last-child {{ border-right: 0; }}
        .dq-hero-facts span, .dq-metric-label, .dq-section-copy, .dq-refresh-note {{ color: var(--dq-muted); }}
        .dq-hero-facts strong {{ color: var(--dq-text); }}
        div[role="radiogroup"] {{
            padding: 0.34rem;
            gap: 0.32rem;
            border: 1px solid var(--dq-line);
            border-radius: 13px;
            background: rgba(8,20,38,0.86);
            box-shadow: 0 14px 40px rgba(0,0,0,0.18);
        }}
        div[role="radiogroup"] label {{ border-radius: 9px; min-height: 38px; }}
        div[role="radiogroup"] label:has(input:checked) {{
            background: linear-gradient(135deg, rgba(59,130,246,0.92), rgba(37,99,235,0.9));
            box-shadow: 0 7px 20px rgba(37,99,235,0.22);
        }}
        div[role="radiogroup"] label p {{ color: var(--dq-muted) !important; }}
        div[role="radiogroup"] label:has(input:checked) p {{ color: white !important; }}
        .stButton > button {{
            color: #d9e9fb;
            border-color: var(--dq-line);
            border-radius: 10px;
            background: linear-gradient(145deg, var(--dq-surface-2), var(--dq-surface));
        }}
        .stButton > button:hover {{ color: white; border-color: var(--dq-blue-bright); background: var(--dq-surface-3); }}
        .dq-section-intro {{ border-color: var(--dq-line); margin-top: 1.35rem; }}
        .dq-section-index {{
            color: #dbeafe;
            background: linear-gradient(145deg, rgba(59,130,246,0.30), rgba(37,99,235,0.12));
            border: 1px solid rgba(96,165,250,0.24);
        }}
        .dq-section-title {{ color: var(--dq-text); font-size: 0.96rem; }}
        .dq-count-badge {{ color: #bfdbfe; background: rgba(59,130,246,0.12); border: 1px solid rgba(96,165,250,0.2); }}
        .dq-engine-card, .dq-metric-card, .dq-panel, .dq-chart-frame, .dq-card, .dq-narrative-card, .dq-ops-node, .dq-matrix-row {{
            border: 1px solid var(--dq-line);
            border-radius: 14px;
            background: linear-gradient(150deg, rgba(16,31,55,0.96), rgba(9,20,38,0.96));
            box-shadow: 0 15px 38px rgba(0,0,0,0.2), inset 0 1px 0 rgba(255,255,255,0.025);
        }}
        .dq-engine-card {{ min-height: 76px; }}
        .dq-engine-symbol {{ color: #bfdbfe; background: rgba(59,130,246,0.16); border: 1px solid rgba(96,165,250,0.18); }}
        .dq-engine-name, .dq-metric-value, .dq-activity-line strong {{ color: var(--dq-text); }}
        .dq-engine-market {{ color: var(--dq-muted); }}
        .dq-engine-state.on {{ color: var(--dq-green); }}
        .dq-engine-state.off {{ color: var(--dq-amber); }}
        .dq-metric-card {{ min-height: 106px; padding: 0.94rem 1rem 0.82rem; }}
        .dq-metric-card:hover {{ transform: translateY(-2px); border-color: var(--dq-line-strong); box-shadow: 0 20px 44px rgba(0,0,0,0.28); }}
        .dq-metric-rule {{ height: 3px; box-shadow: 0 0 18px currentColor; }}
        .dq-activity-line {{
            color: var(--dq-muted);
            border: 1px solid var(--dq-line);
            border-left: 3px solid var(--dq-blue);
            background: rgba(9,22,42,0.72);
            border-radius: 11px;
        }}
        div[data-testid="stDataFrame"] {{
            border: 1px solid var(--dq-line);
            border-radius: 14px;
            background: var(--dq-surface);
            box-shadow: 0 16px 40px rgba(0,0,0,0.2);
        }}
        .dq-empty-state {{ color: var(--dq-muted); border-color: var(--dq-line); background: rgba(9,22,42,0.62); border-radius: 14px; }}
        .dq-section-tag {{ color: var(--dq-blue-bright); }}
        [data-testid="stAlert"] {{
            color: #fde9a8;
            border: 1px solid rgba(251,191,36,0.26);
            border-radius: 13px;
            background: linear-gradient(135deg, rgba(74,52,12,0.72), rgba(44,35,13,0.62));
            box-shadow: 0 12px 30px rgba(0,0,0,0.16);
        }}
        .dq-mobile-app {{ max-width: 680px; }}
        .dq-mobile-topbar {{
            padding: 0.78rem 0.82rem;
            border: 1px solid var(--dq-line);
            border-radius: 16px;
            background: linear-gradient(135deg, rgba(16,31,55,0.98), rgba(8,19,37,0.98));
            box-shadow: 0 18px 50px rgba(0,0,0,0.28);
        }}
        .dq-mobile-title, .dq-mobile-symbol {{ color: var(--dq-text); }}
        .dq-mobile-subtitle, .dq-mobile-caption, .dq-mobile-section span, .dq-mobile-card-grid span, .dq-mobile-back, .dq-mobile-install {{ color: var(--dq-muted); }}
        .dq-mobile-live {{ color: var(--dq-green); }}
        .dq-mobile-live i {{ background: var(--dq-green); box-shadow: 0 0 0 4px rgba(52,211,153,0.1); }}
        .dq-mobile-live.off {{ color: var(--dq-amber); }}
        .dq-mobile-live.off i {{ background: var(--dq-amber); }}
        .dq-mobile-balance {{
            position: relative;
            overflow: hidden;
            padding: 1.25rem;
            border: 1px solid rgba(96,165,250,0.28);
            border-radius: 18px;
            background: linear-gradient(145deg, rgba(25,58,105,0.92), rgba(10,28,54,0.96));
            box-shadow: 0 22px 55px rgba(0,0,0,0.3);
        }}
        .dq-mobile-balance::after {{ content:""; position:absolute; width:180px; height:180px; right:-65px; top:-90px; border-radius:50%; background:rgba(59,130,246,0.22); filter:blur(2px); }}
        .dq-mobile-kicker {{ color: #bfdbfe; }}
        .dq-mobile-pl {{ position: relative; z-index: 1; color: white; font-size: 2.5rem; }}
        .dq-mobile-pl.positive {{ color: #6ee7b7; }}
        .dq-mobile-pl.negative {{ color: #fda4af; }}
        .dq-mobile-stat-grid {{ gap: 0.58rem; }}
        .dq-mobile-stat, .dq-mobile-engine, .dq-mobile-card {{
            border: 1px solid var(--dq-line);
            border-radius: 14px;
            background: linear-gradient(145deg, rgba(16,31,55,0.96), rgba(9,20,38,0.96));
            box-shadow: 0 12px 30px rgba(0,0,0,0.16);
        }}
        .dq-mobile-stat {{ padding: 0.86rem; }}
        .dq-mobile-stat span {{ color: var(--dq-muted); }}
        .dq-mobile-stat strong, .dq-mobile-card-grid strong {{ color: var(--dq-text); }}
        .dq-mobile-engine strong {{ color: var(--dq-green); }}
        .dq-mobile-engine strong.off {{ color: var(--dq-amber); }}
        .dq-mobile-section {{ color: var(--dq-text); margin-top: 1.05rem; }}
        .dq-mobile-card {{ padding: 0.88rem 0.92rem; margin-bottom: 0.55rem; }}
        .dq-mobile-tag {{ color: #bfdbfe; background: rgba(59,130,246,0.12); border: 1px solid rgba(96,165,250,0.16); border-radius: 999px; }}
        .dq-mobile-card-grid strong.positive {{ color: var(--dq-green); }}
        .dq-mobile-card-grid strong.negative {{ color: var(--dq-red); }}
        .dq-mobile-back a {{ color: var(--dq-blue-bright); }}
        @media (max-width: 768px) {{
            .main .block-container, [data-testid="stMainBlockContainer"] {{ padding: 0.7rem 0.72rem 2rem; }}
            .dq-shell-header {{ border-radius: 16px; }}
            .dq-desk-hero {{ min-height: auto; padding: 1.25rem; }}
            .dq-equity-value {{ font-size: 2.5rem; }}
            .dq-hero-facts {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
            .dq-mobile-pl {{ font-size: 2.35rem; }}
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )


def _direction_arrow(current_value, previous_value):
    if previous_value is None:
        return ""
    delta = _as_float(current_value, 0.0) - _as_float(previous_value, 0.0)
    if delta > 0:
        return "↑"
    if delta < 0:
        return "↓"
    return "→"


def _metric_card(container, label, value, style_key="neutral", trend_arrow=""):
    color = STATUS_COLORS.get(style_key, STATUS_COLORS["neutral"])
    arrow_html = f" <span style='font-size:0.95rem;'>{trend_arrow}</span>" if trend_arrow else ""
    container.markdown(
        f"<div class='dq-metric-card dq-status-{str(style_key or 'neutral').lower()}'>"
        f"<div class='dq-metric-label'>{label}</div>"
        f"<div class='dq-metric-value' style='color:{color};'>{value}{arrow_html}</div>"
        f"<div class='dq-metric-rule' style='background:{color};'></div></div>",
        unsafe_allow_html=True,
    )


def _badge(container, text, style="healthy"):
    css_class = "dq-badge" if style == "healthy" else "dq-badge dq-badge-neutral"
    container.markdown(f"<span class='{css_class}'>{text}</span>", unsafe_allow_html=True)


def _empty_state(message):
    st.markdown(f"<div class='dq-empty-state'>{message}</div>", unsafe_allow_html=True)


def _render_component_error(component_name: str):
    safe_name = sanitize_text(component_name, "Component")
    st.markdown(
        f"<div class='dq-alert'><strong>{safe_name}</strong> is temporarily unavailable. The rest of the dashboard remains functional.</div>",
        unsafe_allow_html=True,
    )


def _render_with_error_guard(component_name: str, renderer, *args):
    try:
        renderer(*args)
        return True
    except Exception as exc:
        st.warning(f"{sanitize_text(component_name, 'Component')} unavailable ({sanitize_text(type(exc).__name__, 'Error')})")
        _render_component_error(component_name)
        return False


def _safe_plotly_chart(fig, fallback_message):
    if fig is None:
        st.info(fallback_message)
        return
    try:
        st.plotly_chart(fig, width="stretch")
    except Exception:
        st.info(fallback_message)


def render_loading_skeleton():
    st.markdown("<div class='dq-skeleton'></div><div class='dq-skeleton'></div><div class='dq-skeleton'></div>", unsafe_allow_html=True)


def live_scan_blocked(payload):
    latest_run = dict(payload.get("latest_run") or {})
    return (
        str(latest_run.get("trading_mode") or "").upper() == "LIVE"
        and str(latest_run.get("stop_reason") or "").startswith("stock_universe_unavailable_")
    )


def render_header(payload, view):
    clock = build_market_clock()
    refresh_parts = format_compact_timestamp(st.session_state.get("dashboard_last_refresh"))
    worker_parts = format_compact_timestamp((payload.get("latest_run") or {}).get("run_timestamp"))
    now_parts = format_compact_timestamp(datetime.now(timezone.utc).isoformat())
    service_active = bool((payload.get("service_health") or {}).get("continuous_service_active"))
    last_run_age = _seconds_since_iso((payload.get("latest_run") or {}).get("run_timestamp"))
    runner_recent = last_run_age is not None and last_run_age <= 60 * 30
    bot_state = "RUNNING" if service_active or runner_recent else "STOPPED"
    if bot_state == "RUNNING" and live_scan_blocked(payload):
        bot_state = "SCAN BLOCKED"
    market_is_open = bool(view.get("market_is_open"))
    market_label = "MARKET OPEN" if market_is_open else "MARKET CLOSED"
    bot_net_pl = _as_float(view.get("bot_net_pl"), 0.0)
    bot_net_pl_class = "positive" if bot_net_pl > 0 else "negative" if bot_net_pl < 0 else "flat"
    account_display = build_account_display(view)
    data_profile = _safe_text(view.get("dashboard_data_profile"), "paper-account")
    if "live" in data_profile.lower():
        portfolio_label = "LIVE ACCOUNT PORTFOLIO"
    else:
        portfolio_label = "TRIAL PAPER PORTFOLIO" if "micro" in data_profile.lower() else "ORIGINAL PAPER PORTFOLIO"
    st.markdown(
        f"""
        <div class='dq-shell-header'>
            <div class='dq-desk-topline'>
                <div class='dq-brand-lockup'>
                    <span class='dq-brand-mark'>DQ</span>
                    <span><span class='dq-brand-name'>Deal Quant</span><span class='dq-brand-mode'>{UI_BUILD_LABEL}</span></span>
                </div>
                <div class='dq-desk-statuses'>
                    <span class='dq-desk-pill {'live' if bot_state == 'RUNNING' else 'idle'}'><i></i>BOT {bot_state}</span>
                    <span class='dq-desk-pill {'live' if market_is_open else 'idle'}'><i></i>{market_label}</span>
                    <a class='dq-desk-pill' href='?mobile=1' target='_self'>PHONE</a>
                    <span class='dq-desk-clock' title='{_safe_text(now_parts['full'])}'>{_safe_text(now_parts['time'])}</span>
                </div>
            </div>
            <div class='dq-desk-hero'>
                <div class='dq-equity-block'>
                    <div class='dq-eyebrow'>{portfolio_label}</div>
                    <div class='dq-equity-value'>{account_display['portfolio_value']}</div>
                    <div class='dq-equity-change {bot_net_pl_class}'>{'+' if bot_net_pl > 0 else ''}{format_currency(bot_net_pl)} realized from closed trades</div>
                </div>
                <div class='dq-hero-facts'>
                    <div><span>Open positions</span><strong>{account_display['open_positions']}</strong></div>
                    <div><span>Available cash</span><strong>{account_display['cash']}</strong></div>
                    <div><span>Last bot check</span><strong title='{_safe_text(worker_parts['full'])}'>{_safe_text(worker_parts['relative'])}</strong></div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if not view.get("account_data_available"):
        st.warning(
            "Current account snapshot unavailable. Balances and positions are hidden instead of being shown as zero."
        )

    status_col, refresh_col = st.columns([9.0, 1.0])
    with status_col:
        account_mode_label = "read-only LIVE account" if "live" in data_profile.lower() else "read-only PAPER account"
        st.markdown(
            f"<div class='dq-refresh-note' title='{_safe_text(refresh_parts['full'])}'>"
            f"{_safe_text(refresh_parts['relative'])} · {account_mode_label} · "
            f"{_safe_text(view.get('account_source'), 'unknown source')} · "
            f"{_safe_text(view.get('dashboard_data_profile'), 'unspecified profile')}</div>",
            unsafe_allow_html=True,
        )
    with refresh_col:
        if st.button("Refresh", key="dashboard_refresh_button", help="Refresh dashboard read-only data only"):
            request_dashboard_refresh()
    if st.session_state.get("dashboard_last_manual_refresh_status"):
        st.success(st.session_state.get("dashboard_last_manual_refresh_status"))


def render_status_header(payload, view):
    status = build_monitor_status_snapshot(payload, view)
    warning_flags = []
    if str(status.get("trading_mode", "")).upper() == "LIVE":
        warning_flags.append("TRADING MODE IS LIVE")
    if status.get("kill_switch") == "ON":
        warning_flags.append("KILL SWITCH IS ON")
    if status.get("heartbeat_stale"):
        warning_flags.append("SERVICE HEARTBEAT IS STALE")

    st.markdown("### Live Monitor Status")
    cols = st.columns(4)
    _metric_card(cols[0], "Bot Service", status.get("bot_service", "STOPPED"), "healthy" if status.get("bot_service") == "RUNNING" else "error")
    _metric_card(cols[1], "Dashboard Service", status.get("dashboard_service", "RUNNING"), "healthy")
    _metric_card(cols[2], "Trading Mode", status.get("trading_mode", "PAPER"), "critical" if status.get("trading_mode") == "LIVE" else "healthy")
    _metric_card(cols[3], "Autonomous PAPER Trading", status.get("autonomous_paper_trading", "DISABLED"), "healthy" if status.get("autonomous_paper_trading") == "ENABLED" else "warning")

    cols2 = st.columns(4)
    _metric_card(cols2[0], "PAPER Execution", status.get("paper_execution", "DISABLED"), "healthy" if status.get("paper_execution") == "ENABLED" else "warning")
    _metric_card(cols2[1], "Kill Switch", status.get("kill_switch", "OFF"), "critical" if status.get("kill_switch") == "ON" else "healthy")
    _metric_card(cols2[2], "Dry Run", status.get("dry_run", "ON"), "warning" if status.get("dry_run") == "ON" else "healthy")
    _metric_card(cols2[3], "Controlled Validation", status.get("controlled_validation", "OFF"), "warning" if status.get("controlled_validation") == "ON" else "healthy")

    cols3 = st.columns(4)
    _metric_card(cols3[0], "Last Scan Start", status.get("last_scan_start", "Unknown"), "neutral")
    _metric_card(cols3[1], "Last Scan Finish", status.get("last_scan_finish", "Unknown"), "neutral")
    _metric_card(cols3[2], "Scan Duration (s)", _safe_text(status.get("scan_duration_seconds"), "Unknown"), "neutral")
    _metric_card(cols3[3], "Symbols Considered", int(status.get("symbols_considered") or 0), "neutral")

    cols4 = st.columns(4)
    _metric_card(cols4[0], "Candidates Selected", int(status.get("candidates_selected") or 0), "neutral")
    _metric_card(cols4[1], "Orders Requested Today", int(status.get("orders_requested_today") or 0), "neutral")
    _metric_card(cols4[2], "Orders Submitted Today", int(status.get("orders_submitted_today") or 0), "neutral")
    _metric_card(cols4[3], "Orders Filled Today", int(status.get("orders_filled_today") or 0), "neutral")

    cols5 = st.columns(3)
    _metric_card(cols5[0], "Open PAPER Positions", int(status.get("open_paper_positions") or 0), "neutral")
    _metric_card(cols5[1], "Last Order Event", status.get("last_order_event", "Unknown"), "neutral")
    _metric_card(cols5[2], "Last Broker Check", status.get("last_broker_check", "Unknown"), "neutral")

    cols6 = st.columns(2)
    _metric_card(cols6[0], "Latest Rejection Reason", status.get("latest_rejection_reason", "None"), "warning" if status.get("latest_rejection_reason") not in {"", "None"} else "healthy")
    _metric_card(cols6[1], "Last Error", status.get("last_error", "None"), "warning" if status.get("last_error") not in {"", "None"} else "healthy")

    if warning_flags:
        st.error(" | ".join(warning_flags))


def render_live_readiness_page(payload, view):
    st.markdown("### LIVE Readiness")
    snapshot = build_live_readiness_snapshot(payload, view)

    overall = snapshot.get("overall_status", "NOT READY")
    if overall in {"READY FOR MANUAL LIVE VALIDATION", "READY FOR CONTROLLED LAUNCH"}:
        st.success(overall)
    else:
        st.warning(overall)

    passed = int(snapshot.get("gates_passed") or sum(1 for gate in snapshot.get("gates", []) if gate.get("pass")))
    total = int(snapshot.get("gates_total") or len(snapshot.get("gates", [])))
    observed = int(snapshot.get("matched_observation_days") or 0)
    required = int(snapshot.get("observation_days_required") or 14)
    cols = st.columns(3)
    cols[0].metric("Safety gates", f"{passed}/{total}")
    cols[1].metric("Clean PAPER days", f"{observed}/{required}")
    cols[2].metric("LIVE orders", "BLOCKED")

    blockers = list(snapshot.get("blockers") or [])
    if blockers:
        st.info("Next blockers: " + " · ".join(_safe_text(item) for item in blockers[:5]))

    gate_rows = []
    for gate in snapshot.get("gates", []):
        gate_rows.append(
            {
                "Category": _safe_text(gate.get("category"), "General"),
                "Gate": gate.get("name"),
                "Status": "PASS" if gate.get("pass") else "FAIL",
                "Value": _safe_text(gate.get("value"), "Unknown"),
            }
        )
    st.dataframe(gate_rows)
    if snapshot.get("updated_at"):
        st.caption(f"Last evaluated {format_timestamp_eastern(snapshot.get('updated_at'))}. LIVE execution remains hard-blocked.")
    else:
        st.caption("Read-only readiness checklist. This page does not enable LIVE trading.")


def render_alert_banner(payload, view):
    alert_messages = []
    data_profile = _safe_text(view.get("dashboard_data_profile"), "paper-account").lower()
    broker_direct_live_account = "live" in data_profile and bool(view.get("account_data_available"))
    if view.get("review_required"):
        alert_messages.append("Review required is active")
    if not payload.get("db_connected") and not broker_direct_live_account:
        alert_messages.append("Database disconnected")
    if view.get("bot_health", {}).get("style") == "error":
        alert_messages.append("Bot status reports an error")
    if "stale" in str(view.get("trade_or_skip_reason", "")).lower():
        alert_messages.append("Market data appears stale")
    if "loss limit" in str(view.get("latest_stop_reason", "")).lower() or "loss" in str(view.get("daily_loss_stop_status", "")).lower():
        alert_messages.append("Daily loss stop condition detected")
    pnl_policy = dict(view.get("pnl_policy") or {})
    if bool(pnl_policy.get("block_new_entries")):
        if view.get("pnl_policy_reason") == "daily_loss_stop":
            alert_messages.append(
                "New buys paused: today's account change "
                f"{format_currency(pnl_policy.get('day_pl'))} reached the "
                f"{format_currency(pnl_policy.get('daily_loss_limit'))} daily loss limit. "
                "Existing broker exit orders are unaffected."
            )
        else:
            alert_messages.append(f"P&L guard blocked new entries: {friendly_action_reason(view.get('pnl_policy_reason'))}")

    if alert_messages:
        st.markdown(
            "<div class='dq-alert'><strong>System Alert:</strong> " + " | ".join(alert_messages) + "</div>",
            unsafe_allow_html=True,
        )


def _next_worker_run_text(payload, view):
    latest_run = (payload.get("latest_run") or {}).get("run_timestamp")
    latest_dt = _parse_iso(latest_run)
    if latest_dt is not None:
        return format_timestamp_eastern((latest_dt.astimezone(CENTRAL_TZ) + timedelta(minutes=30)).isoformat())
    return format_timestamp_eastern((datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat())


def _render_signal_panel(view):
    signal_label = view.get("generated_signal", "HOLD")
    signal_style = str(view.get("signal", {}).get("style", "hold")).lower()
    spread = _as_float(view.get("ma_distance"), 0.0)
    crossover = "Short MA above long MA" if spread > 0 else "Short MA below long MA" if spread < 0 else "MAs are aligned"
    freshness = _safe_text(view.get("latest_market_data_timestamp"), "Waiting for the next market-hours update")
    price = view.get("latest_spy_price")
    reason = _safe_text(view.get("trade_or_skip_reason"), "Waiting for the next market-hours update")
    signal_color = STATUS_COLORS.get(signal_style, STATUS_COLORS["neutral"])
    st.markdown(
        f"""
        <div class='dq-panel dq-signal-panel'>
            <div style='display:flex;justify-content:space-between;gap:1rem;align-items:flex-start;'>
                <div>
                    <div class='dq-panel-title'>RULE-BASED SIGNAL — NOT A PRICE PREDICTION</div>
                    <div class='dq-panel-subtitle'>The decision is derived from market data freshness and moving-average separation.</div>
                </div>
                <span class='dq-signal-chip dq-signal-{signal_style}' style='color:{signal_color}; border-color:{signal_color};'>{signal_label}</span>
            </div>
            <div class='dq-signal-grid'>
                <div class='dq-signal-row'><div class='dq-label'>Current price</div><div class='dq-value'>{_safe_text(format_currency(price) if isinstance(price, (int, float)) else price, 'Waiting')}</div></div>
                <div class='dq-signal-row'><div class='dq-label'>Short MA</div><div class='dq-value'>{_safe_text(format_currency(view.get('short_moving_average')) if isinstance(view.get('short_moving_average'), (int, float)) else view.get('short_moving_average'), 'Waiting')}</div></div>
                <div class='dq-signal-row'><div class='dq-label'>Long MA</div><div class='dq-value'>{_safe_text(format_currency(view.get('long_moving_average')) if isinstance(view.get('long_moving_average'), (int, float)) else view.get('long_moving_average'), 'Waiting')}</div></div>
                <div class='dq-signal-row'><div class='dq-label'>MA spread</div><div class='dq-value'>{format_percent(spread)}</div></div>
                <div class='dq-signal-row'><div class='dq-label'>Crossover condition</div><div class='dq-value'>{_safe_text(crossover)}</div></div>
                <div class='dq-signal-row'><div class='dq-label'>Data freshness</div><div class='dq-value'>{freshness}</div></div>
            </div>
            <div class='dq-signal-reason'>{reason}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_spy_chart_frame(payload, view):
    if st.session_state.get("dashboard_timeframe") not in TIMEFRAME_OPTIONS:
        st.session_state["dashboard_timeframe"] = "1D"
    if st.session_state.get("dashboard_timeframe_selector") != st.session_state.get("dashboard_timeframe"):
        st.session_state["dashboard_timeframe_selector"] = st.session_state.get("dashboard_timeframe", "1D")
    timeframe = st.selectbox("Timeframe", TIMEFRAME_OPTIONS, key="dashboard_timeframe_selector")
    st.session_state["dashboard_timeframe"] = timeframe
    signal_history = payload.get("signal_history") or []
    price_points = build_price_points(signal_history, timeframe=timeframe)
    if len(price_points) < 2:
        _empty_state("More market history is needed before the SPY chart can render.")
        return

    st.markdown(
        f"""
        <div class='dq-chart-frame'>
            <div class='dq-chart-toolbar'>
                <div>
                    <div class='dq-panel-title'>SPY MARKET FRAME</div>
                    <div class='dq-panel-subtitle'>A line chart is used when genuine OHLC data is unavailable.</div>
                </div>
                <div class='dq-chart-badges'>
                    <span class='dq-chip {'healthy' if payload.get('db_connected') else 'warning'}'>{'Fresh data' if payload.get('db_connected') else 'Data stale'}</span>
                    <span class='dq-chip {'healthy' if view.get('generated_signal') == 'BUY' else 'neutral' if view.get('generated_signal') == 'HOLD' else 'critical'}'>{view.get('generated_signal', 'HOLD')} SIGNAL</span>
                    <span class='dq-chip neutral'>{_safe_text(view.get('latest_market_data_timestamp'))}</span>
                </div>
            </div>
            <div class='dq-chart-surface'>
        """,
        unsafe_allow_html=True,
    )

    if go is None:
        chart_points = [{"timestamp": point["timestamp"], "value": point["price"]} for point in price_points]
        fig = build_line_chart(chart_points, "SPY", "value")
        _safe_plotly_chart(fig, "Chart is temporarily unavailable")
        st.markdown("</div></div>", unsafe_allow_html=True)
        return

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=[point["timestamp"] for point in price_points],
            y=[point["price"] for point in price_points],
            mode="lines",
            name="SPY price",
            line={"color": "#44a3ff", "width": 2.8},
        )
    )
    if any(point.get("short_ma") is not None for point in price_points):
        fig.add_trace(
            go.Scatter(
                x=[point["timestamp"] for point in price_points],
                y=[point.get("short_ma") for point in price_points],
                mode="lines",
                name="Short MA",
                line={"color": "#21c46b", "width": 1.8, "dash": "solid"},
            )
        )
    if any(point.get("long_ma") is not None for point in price_points):
        fig.add_trace(
            go.Scatter(
                x=[point["timestamp"] for point in price_points],
                y=[point.get("long_ma") for point in price_points],
                mode="lines",
                name="Long MA",
                line={"color": "#f1c75b", "width": 1.8, "dash": "solid"},
            )
        )

    latest_point = price_points[-1]
    fig.add_annotation(
        x=latest_point["timestamp"],
        y=latest_point["price"],
        text=f"Latest {format_currency(latest_point['price'])}",
        showarrow=True,
        arrowhead=2,
        arrowcolor="#44a3ff",
        font={"color": "#e8eefc", "size": 12},
        bgcolor="rgba(7, 12, 20, 0.85)",
        bordercolor="rgba(68, 163, 255, 0.45)",
        borderpad=4,
    )
    fig.update_layout(
        height=430,
        margin={"l": 10, "r": 10, "t": 8, "b": 10},
        xaxis_rangeslider_visible=False,
        legend={"orientation": "h", "yanchor": "bottom", "y": 1.02, "xanchor": "left", "x": 0},
        template="plotly_dark",
    )
    _safe_plotly_chart(fig, "Chart is temporarily unavailable")
    st.markdown("</div></div>", unsafe_allow_html=True)


def _ensure_authenticated(expected_password: str) -> bool:
    if st.session_state.get("dashboard_authenticated"):
        return True

    with st.form("dashboard_auth_form", clear_on_submit=False):
        provided_password = st.text_input("Dashboard Password", type="password", key="dashboard_password_input")
        submitted = st.form_submit_button("Enter Command Center", type="primary")
    if submitted:
        if provided_password and check_dashboard_password(provided_password, expected_password):
            st.session_state["dashboard_authenticated"] = True
            st.session_state["dashboard_password_clear_requested"] = True
            st.session_state["dashboard_auth_error"] = ""
            # Intentional rerun: removes password widget immediately after success.
            st.rerun()
            return True
        st.session_state["dashboard_auth_error"] = "Access denied"
    if st.session_state.get("dashboard_auth_error"):
        st.error(st.session_state.get("dashboard_auth_error"))
    return False


def _render_navigation(pages: list[str]) -> str:
    current_page = st.session_state.get("dashboard_page", pages[0])
    if current_page not in pages:
        current_page = pages[0]
    if st.session_state.get("dashboard_page_selector") not in pages:
        st.session_state["dashboard_page_selector"] = current_page
    selected = st.radio("Navigate", pages, horizontal=True, key="dashboard_page_selector")
    st.session_state["dashboard_page"] = selected
    return selected


def _render_crypto_dashboard_panel(payload, *, detailed: bool = False) -> None:
    crypto = dict(payload.get("crypto") or {})
    top_signal = dict(crypto.get("top_signal") or {})
    last_order = dict(crypto.get("last_order") or {})
    enabled = bool(crypto.get("enabled"))
    cycle_status = friendly_status_text(crypto.get("cycle_status"), "Waiting")
    signal = str(top_signal.get("signal") or "HOLD").upper()
    signal_style = "buy" if signal == "BUY" else "sell" if signal == "SELL" else "neutral"

    st.markdown(
        "<div class='dq-section-heading'><div class='dq-section-heading-title'>Crypto 24/7</div>"
        "<div class='dq-section-heading-note'>Alpaca PAPER · long entries and sell-to-exit · 10% max per coin</div></div>",
        unsafe_allow_html=True,
    )
    columns = st.columns(5)
    _metric_card(columns[0], "Runner", "ENABLED" if enabled else "DISABLED", "healthy" if enabled else "warning")
    _metric_card(columns[1], "Cycle", cycle_status, "neutral")
    _metric_card(columns[2], "Universe", int(crypto.get("universe_count") or 0), "neutral")
    _metric_card(columns[3], "Top Signal", f"{_safe_text(top_signal.get('symbol'), 'None')} · {signal}", signal_style)
    crypto_realized = _as_float(crypto.get("realized_pl"), 0.0)
    _metric_card(columns[4], "Crypto Realized P/L", format_currency(crypto_realized), "buy" if crypto_realized > 0 else "sell" if crypto_realized < 0 else "neutral")

    st.caption(
        f"Last cycle: {format_timestamp_eastern(crypto.get('updated_at'))} · "
        f"{int(crypto.get('scanned_count') or 0)} scanned · "
        f"{int(crypto.get('open_position_count') or 0)} open · "
        f"{format_currency(crypto.get('crypto_exposure'))} exposure · "
        f"last action: {_safe_text(crypto.get('action_reason'), 'waiting')}"
    )
    if crypto.get("error") or crypto.get("status_read_error"):
        st.warning(_safe_text(crypto.get("error") or crypto.get("status_read_error"), "Crypto status unavailable"))

    cancellations = list(crypto.get("recent_cancellations") or [])
    if cancellations:
        latest_cancellation = dict(cancellations[0] or {})
        st.warning(
            f"Latest automatic cancellation: {_safe_text(latest_cancellation.get('symbol'), 'Unknown')} "
            f"{_safe_text(latest_cancellation.get('side'), '').upper()} was unfilled for "
            f"{round(_as_float(latest_cancellation.get('order_age_minutes'), 0.0), 1)} minutes. "
            "The bot canceled the stale order so it would not block future trades."
        )

    if not detailed:
        return

    positions = list(crypto.get("positions") or [])
    position_rows = [
        {
            "Symbol": _safe_text(row.get("symbol"), "N/A"),
            "Units": round(abs(_as_float(row.get("quantity"), 0.0)), 8),
            "Avg entry": format_currency(row.get("average_entry_price")),
            "Last": format_currency(row.get("current_price")),
            "Exposure": format_currency(abs(_as_float(row.get("market_value"), 0.0))),
        }
        for row in positions
    ]
    st.markdown("#### Open crypto positions")
    if position_rows:
        st.dataframe(position_rows)
    else:
        _empty_state("No open crypto PAPER positions yet.")

    signals = list(crypto.get("signals") or [])
    signal_rows = [
        {
            "Symbol": _safe_text(row.get("symbol"), "N/A"),
            "Signal": _safe_text(row.get("signal"), "HOLD"),
            "Score": round(_as_float(row.get("score"), 0.0), 2),
            "Price": format_currency(row.get("latest_price")),
            "90m": format_percent(row.get("return_90m"), "0.00%"),
            "6h": format_percent(row.get("return_6h"), "0.00%"),
            "RSI": round(_as_float(row.get("rsi_14"), 0.0), 1),
            "Reason": _safe_text(row.get("reason"), "N/A"),
        }
        for row in signals[:25]
    ]
    st.markdown("#### Latest crypto signals")
    if signal_rows:
        st.dataframe(signal_rows)
    else:
        _empty_state("The first crypto cycle has not completed yet.")

    cancellation_rows = [
        {
            "Canceled": format_timestamp_eastern(row.get("canceled_at") or row.get("updated_at")),
            "Symbol": _safe_text(row.get("symbol"), "N/A"),
            "Side": _safe_text(row.get("side"), "N/A").upper(),
            "Age": f"{round(_as_float(row.get('order_age_minutes'), 0.0), 1)} min",
            "Filled": round(_as_float(row.get("filled_quantity"), 0.0), 8),
            "Reason": "Stale unfilled bot order",
        }
        for row in cancellations[:20]
    ]
    st.markdown("#### Automatic crypto cancellations")
    if cancellation_rows:
        st.dataframe(cancellation_rows)
    else:
        _empty_state("No automatic crypto cancellations recorded.")

    orders = list(crypto.get("recent_orders") or [])
    if last_order and not orders:
        orders = [last_order]
    order_rows = [
        {
            "Time": format_timestamp_eastern(row.get("event_timestamp") or row.get("updated_at") or row.get("timestamp")),
            "Symbol": _safe_text(row.get("symbol"), "N/A"),
            "Side": _safe_text(row.get("side"), "N/A").upper(),
            "Units": round(abs(_as_float(row.get("filled_quantity") or row.get("quantity"), 0.0)), 8),
            "Fill": format_currency(row.get("average_fill_price") or row.get("reference_price")),
            "Status": friendly_status_text(row.get("safe_order_status") or row.get("status"), "Unknown"),
        }
        for row in orders[:20]
    ]
    st.markdown("#### Recent crypto orders")
    if order_rows:
        st.dataframe(order_rows)
    else:
        _empty_state("No crypto PAPER orders yet.")


def render_crypto_page(payload, view):
    st.markdown("<div class='dq-section-tag'>CRYPTO</div>", unsafe_allow_html=True)
    _render_crypto_dashboard_panel(payload, detailed=True)


def _render_options_dashboard_panel(payload, *, detailed: bool = False) -> None:
    options = dict(payload.get("options") or {})
    top_signal = dict(options.get("top_signal") or {})
    last_order = dict(options.get("last_order") or {})
    enabled = bool(options.get("enabled"))
    cycle_status = friendly_status_text(options.get("cycle_status"), "Waiting")
    signal = str(top_signal.get("signal") or "HOLD").upper()
    signal_style = "buy" if signal == "CALL" else "sell" if signal == "PUT" else "neutral"

    st.markdown(
        "<div class='dq-section-heading'><div class='dq-section-heading-title'>Options</div>"
        "<div class='dq-section-heading-note'>Alpaca PAPER · long calls/puts · defined premium risk · 10% max per position</div></div>",
        unsafe_allow_html=True,
    )
    columns = st.columns(5)
    _metric_card(columns[0], "Runner", "ENABLED" if enabled else "DISABLED", "healthy" if enabled else "warning")
    _metric_card(columns[1], "Cycle", cycle_status, "neutral")
    _metric_card(columns[2], "Underlyings", int(options.get("underlying_count") or 0), "neutral")
    _metric_card(columns[3], "Top Signal", f"{_safe_text(top_signal.get('symbol'), 'None')} · {signal}", signal_style)
    options_realized = _as_float(options.get("realized_pl"), 0.0)
    _metric_card(columns[4], "Options Realized P/L", format_currency(options_realized), "buy" if options_realized > 0 else "sell" if options_realized < 0 else "neutral")
    st.caption(
        f"Last cycle: {format_timestamp_eastern(options.get('updated_at'))} · "
        f"{int(options.get('scanned_count') or 0)} scanned · "
        f"{int(options.get('call_signal_count') or 0)} calls / {int(options.get('put_signal_count') or 0)} puts · "
        f"{int(options.get('open_position_count') or 0)} open · "
        f"{format_currency(options.get('options_exposure'))} exposure · "
        f"last action: {_safe_text(options.get('action_reason'), 'waiting')}"
    )
    if options.get("error") or options.get("status_read_error"):
        st.warning(_safe_text(options.get("error") or options.get("status_read_error"), "Options status unavailable"))
    if not detailed:
        return

    positions = list(options.get("positions") or [])
    position_rows = [
        {
            "Contract": _safe_text(row.get("symbol"), "N/A"),
            "Contracts": int(abs(_as_float(row.get("quantity"), 0.0))),
            "Avg premium": format_currency(row.get("average_entry_price")),
            "Last premium": format_currency(row.get("current_price")),
            "Market value": format_currency(abs(_as_float(row.get("market_value"), 0.0))),
        }
        for row in positions
    ]
    st.markdown("#### Open option positions")
    if position_rows:
        st.dataframe(position_rows)
    else:
        _empty_state("No open options PAPER positions yet.")

    signals = list(options.get("signals") or [])
    signal_rows = [
        {
            "Underlying": _safe_text(row.get("symbol"), "N/A"),
            "Signal": _safe_text(row.get("signal"), "HOLD"),
            "Score": round(_as_float(row.get("score"), 50.0), 2),
            "Confidence": format_percent(row.get("confidence"), "0.00%"),
            "Price": format_currency(row.get("latest_price")),
            "90m": format_percent(row.get("return_90m"), "0.00%"),
            "6h": format_percent(row.get("return_6h"), "0.00%"),
            "Reason": _safe_text(row.get("reason"), "N/A"),
        }
        for row in signals[:25]
    ]
    st.markdown("#### Underlying signals")
    if signal_rows:
        st.dataframe(signal_rows)
    else:
        _empty_state("The first market-hours options cycle has not completed yet.")

    orders = list(options.get("recent_orders") or [])
    if last_order and not orders:
        orders = [last_order]
    order_rows = [
        {
            "Time": format_timestamp_eastern(row.get("event_timestamp") or row.get("updated_at") or row.get("timestamp")),
            "Contract": _safe_text(row.get("symbol"), "N/A"),
            "Side": _safe_text(row.get("side"), "N/A").upper(),
            "Intent": _safe_text(row.get("position_intent"), "N/A"),
            "Contracts": int(abs(_as_float(row.get("filled_quantity") or row.get("quantity"), 0.0))),
            "Price": format_currency(row.get("average_fill_price") or row.get("limit_price")),
            "Status": friendly_status_text(row.get("safe_order_status") or row.get("status"), "Unknown"),
        }
        for row in orders[:20]
    ]
    st.markdown("#### Recent option orders")
    if order_rows:
        st.dataframe(order_rows)
    else:
        _empty_state("No options PAPER orders yet.")


def render_options_page(payload, view):
    st.markdown("<div class='dq-section-tag'>OPTIONS</div>", unsafe_allow_html=True)
    _render_options_dashboard_panel(payload, detailed=True)


def render_command_center_page(payload, view):
    summary = build_compact_dashboard_summary(payload, view)
    status = summary["status"]
    entry_policy = dict((payload.get("latest_account") or {}).get("portfolio_entry_policy") or {})
    stock_market = "Open" if bool(view.get("market_is_open")) else "Closed"
    trading_enabled = (
        status.get("kill_switch") != "ON"
        and status.get("entry_submission") == "ENABLED"
        and not bool(entry_policy.get("exit_only"))
        and not bool((view.get("pnl_policy") or {}).get("block_new_entries"))
        and not live_scan_blocked(payload)
        and bool(view.get("market_is_open"))
    )
    engine_items = [("EQ", "Stocks only", "Market closed" if stock_market == "Closed" else "Enabled" if trading_enabled else "Paused", stock_market, trading_enabled)]
    engine_html = "".join(
        "<div class='dq-engine-card'>"
        f"<span class='dq-engine-symbol'>{_safe_text(symbol)}</span>"
        f"<div><div class='dq-engine-name'>{_safe_text(name)}</div><div class='dq-engine-market'>{_safe_text(market)}</div></div>"
        f"<div class='dq-engine-state {'on' if enabled else 'off'}'><i></i>{_safe_text(state)}</div>"
        "</div>"
        for symbol, name, state, market, enabled in engine_items
    )
    st.markdown(
        "<div class='dq-section-intro'><div><span class='dq-section-index'>01</span>"
        "<div><div class='dq-section-title'>Trading status</div><div class='dq-section-copy'>What can trade right now</div></div></div></div>"
        f"<div class='dq-engine-grid'>{engine_html}</div>",
        unsafe_allow_html=True,
    )
    if entry_policy.get("exit_only"):
        reasons = ", ".join(str(item).replace("_", " ") for item in entry_policy.get("reasons") or [])
        st.warning(
            f"EXIT-ONLY MODE: new stock entries are paused while the portfolio normalizes. "
            f"Gross exposure {float(entry_policy.get('gross_exposure_percent') or 0.0):.1f}% · "
            f"{int(entry_policy.get('open_stock_positions') or 0)} positions · {reasons}. "
            "Existing exit rules remain active; no automatic liquidation is enabled."
        )

    render_daily_decision_report(payload)

    st.markdown(
        "<div class='dq-section-intro dq-profit-heading'><div><span class='dq-section-index'>02</span>"
        "<div><div class='dq-section-title'>Realized profit / loss</div><div class='dq-section-copy'>Money made or lost only after the bot completes a sell</div></div></div></div>",
        unsafe_allow_html=True,
    )
    top = st.columns(2)
    bot_net_pl = _as_float(view.get("bot_net_pl"), 0.0)
    realized_values = [
        ("Realized Stock P/L", bot_net_pl),
        ("Completed Stock Trades", int(view.get("stock_closed_trade_count") or 0)),
    ]
    for column, (label, value) in zip(top, realized_values):
        display = format_currency(value) if label != "Completed Stock Trades" else value
        _metric_card(column, label, display, "buy" if label != "Completed Stock Trades" and value > 0 else "sell" if label != "Completed Stock Trades" and value < 0 else "neutral")
    st.caption(
        f"Total from {int(view.get('closed_trade_count') or 0)} completed trades. "
        "Buying or holding does not change this number; a completed sell adds its profit or loss."
    )

    pnl_policy = dict(view.get("pnl_policy") or {})
    pnl_state = _safe_text(view.get("pnl_policy_status"), "ARMED")
    cash_adjustment = _as_float(view.get("intraday_adjustments"), 0.0)
    cash_adjustment_note = (
        f" · cash adjustment {format_currency(cash_adjustment)} excluded"
        if abs(cash_adjustment) >= 0.005
        else ""
    )
    st.markdown(
        f"<div class='dq-activity-line'><span>P&amp;L guard</span><strong>{pnl_state}</strong> · "
        f"today {format_currency(pnl_policy.get('day_pl'))} ({format_percent(_as_float(pnl_policy.get('day_return_percent'), 0.0))}) · "
        f"daily entry stop {format_currency(pnl_policy.get('daily_loss_limit'))} · "
        f"{int(pnl_policy.get('consecutive_losses') or 0)}/{int(pnl_policy.get('maximum_consecutive_losses') or 3)} consecutive losses"
        f"{cash_adjustment_note}</div>",
        unsafe_allow_html=True,
    )

    render_alert_banner(payload, view)

    if summary.get("short_position_count"):
        st.markdown(
            f"<div class='dq-short-alert'><strong>Short position:</strong> {summary['short_position_count']} open. "
            "Direction shows SHORT while quantity stays positive.</div>",
            unsafe_allow_html=True,
        )

    st.markdown(
        f"<div class='dq-section-intro'><div><span class='dq-section-index'>03</span>"
        f"<div><div class='dq-section-title'>Open positions</div><div class='dq-section-copy'>Current holdings, exposure, and open P&amp;L</div></div></div>"
        f"<span class='dq-count-badge'>{len(summary['position_rows'])}</span></div>",
        unsafe_allow_html=True,
    )
    if not view.get("account_data_available"):
        _empty_state("Current position data is unavailable.")
    elif summary["position_rows"]:
        st.dataframe(summary["position_rows"])
    else:
        _empty_state("No open paper positions.")

    st.markdown(
        f"<div class='dq-section-intro'><div><span class='dq-section-index'>04</span>"
        f"<div><div class='dq-section-title'>Order history</div><div class='dq-section-copy'>Ten latest broker-confirmed orders</div></div></div>"
        f"<span class='dq-count-badge'>{len(summary['order_rows'])}</span></div>",
        unsafe_allow_html=True,
    )
    if summary["order_rows"]:
        st.dataframe(summary["order_rows"])
    else:
        _empty_state("No paper orders have been recorded yet.")

    scan = summary["scan"]
    st.markdown(
        f"<div class='dq-activity-line'><span>Latest stock scan</span><strong>{_safe_text(scan['status'])}</strong> · "
        f"{scan['symbols']} checked · {scan['eligible']} passed · {_safe_text(scan['outcome'])}</div>",
        unsafe_allow_html=True,
    )


def _render_mobile_position_cards(rows, *, limit=None):
    selected = list(rows or [])[:limit] if limit is not None else list(rows or [])
    if not selected:
        _empty_state("No open paper positions.")
        return
    for row in selected:
        open_pl = _safe_text(row.get("Open P/L"), "$0.00")
        st.markdown(
            "<div class='dq-mobile-card'>"
            "<div class='dq-mobile-card-top'>"
            f"<span class='dq-mobile-symbol'>{_safe_text(row.get('Symbol'), 'N/A')}</span>"
            f"<span class='dq-mobile-tag'>{_safe_text(row.get('Asset'), 'Stock')} · {_safe_text(row.get('Direction'), 'LONG')}</span>"
            "</div><div class='dq-mobile-card-grid'>"
            f"<div><span>Exposure</span><strong>{_safe_text(row.get('Exposure'), '$0.00')}</strong></div>"
            f"<div><span>Open P/L</span><strong>{open_pl}</strong></div>"
            f"<div><span>Last</span><strong>{_safe_text(row.get('Last'), '$0.00')}</strong></div>"
            f"<div><span>Quantity</span><strong>{_safe_text(row.get('Quantity'), '0')}</strong></div>"
            f"<div><span>Avg entry</span><strong>{_safe_text(row.get('Avg entry'), '$0.00')}</strong></div>"
            "</div></div>",
            unsafe_allow_html=True,
        )


def _render_mobile_order_cards(rows, *, limit=None):
    selected = list(rows or [])[:limit] if limit is not None else list(rows or [])
    if not selected:
        _empty_state("No paper orders have been recorded yet.")
        return
    for row in selected:
        realized_text = _safe_text(row.get("Realized P/L"), "—")
        realized_value = _as_float(str(realized_text).replace("$", "").replace(",", ""), 0.0)
        realized_class = "positive" if realized_value > 0 else "negative" if realized_value < 0 else ""
        st.markdown(
            "<div class='dq-mobile-card'>"
            "<div class='dq-mobile-card-top'>"
            f"<span class='dq-mobile-symbol'>{_safe_text(row.get('Symbol'), 'N/A')}</span>"
            f"<span class='dq-mobile-tag'>{_safe_text(row.get('Side'), 'HOLD')} · {_safe_text(row.get('Status'), 'Unknown')}</span>"
            "</div><div class='dq-mobile-card-grid'>"
            f"<div><span>Order</span><strong>{_safe_text(row.get('Order type'), 'Market')}</strong></div>"
            f"<div><span>Quantity</span><strong>{_safe_text(row.get('Quantity'), '0')}</strong></div>"
            f"<div><span>Fill price</span><strong>{_safe_text(row.get('Fill price'), 'Pending')}</strong></div>"
            f"<div><span>Closed P/L</span><strong class='{realized_class}'>{realized_text}</strong></div>"
            f"<div style='grid-column:1/-1'><span>Time</span><strong>{_safe_text(row.get('Time'), 'Waiting')}</strong></div>"
            "</div></div>",
            unsafe_allow_html=True,
        )


def render_mobile_command_center(payload, view):
    summary = build_compact_dashboard_summary(payload, view)
    status = dict(summary.get("status") or {})
    service_active = status.get("bot_service") == "RUNNING"
    scan_blocked = live_scan_blocked(payload)
    market_open = bool(view.get("market_is_open"))
    total_pl = _as_float(view.get("bot_net_pl"), 0.0)
    total_class = "positive" if total_pl > 0 else "negative" if total_pl < 0 else ""
    account_display = build_account_display(view)
    data_profile = _safe_text(view.get("dashboard_data_profile"), "paper-account")
    if "live" in data_profile.lower():
        account_label = "LIVE ACCOUNT"
    else:
        account_label = "300 TRIAL" if "micro" in data_profile.lower() else "ORIGINAL PAPER"
    entry_policy = dict((payload.get("latest_account") or {}).get("portfolio_entry_policy") or {})
    stock_enabled = (
        status.get("kill_switch") != "ON"
        and status.get("entry_submission") == "ENABLED"
        and not bool(entry_policy.get("exit_only"))
        and not bool((view.get("pnl_policy") or {}).get("block_new_entries"))
        and not scan_blocked
        and market_open
    )

    st.markdown(
        "<div class='dq-mobile-topbar'>"
        "<div class='dq-mobile-brand'><span class='dq-brand-mark'>DQ</span>"
        f"<div><div class='dq-mobile-title'>Deal Quant</div><div class='dq-mobile-subtitle'>{account_label} · STOCKS</div></div></div>"
        f"<div class='dq-mobile-live {'' if service_active and not scan_blocked else 'off'}'><i></i>"
        f"{'SCAN BLOCKED' if scan_blocked else 'BOT ON' if service_active else 'BOT OFF'}</div>"
        "</div>",
        unsafe_allow_html=True,
    )
    if st.button(
        "Refresh dashboard",
        key="mobile_dashboard_refresh_button",
        type="primary",
        width="stretch",
        help="Reload the latest read-only balances, positions, orders, and profit data",
    ):
        request_dashboard_refresh("Mobile dashboard data refreshed")
    if not view.get("account_data_available"):
        st.warning("Current account snapshot unavailable. Balance and position totals are temporarily hidden.")
    if scan_blocked:
        st.warning("Stock scanning could not load the tradable universe. New entries are blocked until it recovers; existing position exits continue to run.")

    st.markdown(
        "<div class='dq-mobile-balance'>"
        "<div class='dq-mobile-kicker'>Profit after completed sells</div>"
        f"<div class='dq-mobile-pl {total_class}'>{format_currency(total_pl)}</div>"
        f"<div class='dq-mobile-caption'>Locked-in result from {int(view.get('closed_trade_count') or 0)} completed trades. Open price changes are separate.</div>"
        "</div>",
        unsafe_allow_html=True,
    )
    st.markdown(
        "<div class='dq-mobile-stat-grid'>"
        f"<div class='dq-mobile-stat'><span>Portfolio value</span><strong>{account_display['portfolio_value']}</strong></div>"
        f"<div class='dq-mobile-stat'><span>Cash</span><strong>{account_display['cash']}</strong></div>"
        f"<div class='dq-mobile-stat'><span>Positions</span><strong>{account_display['open_positions']}</strong></div>"
        f"<div class='dq-mobile-stat'><span>Market</span><strong>{'OPEN' if market_open else 'CLOSED'}</strong></div>"
        "</div>",
        unsafe_allow_html=True,
    )
    st.caption(
        f"Data source: {_safe_text(view.get('account_source'), 'unknown')} · "
        f"Profile: {_safe_text(view.get('dashboard_data_profile'), 'unspecified')}"
    )

    engines = [("Stocks only", stock_enabled, "Open" if market_open else "Closed")]
    engine_html = "".join(
        f"<div class='dq-mobile-engine'><span>{_safe_text(name)} · {_safe_text(market)}</span>"
        f"<strong class='{'' if enabled else 'off'}'>{'MARKET CLOSED' if market == 'Closed' else 'ENABLED' if enabled else 'PAUSED'}</strong></div>"
        for name, enabled, market in engines
    )
    st.markdown(f"<div class='dq-mobile-engine-row'>{engine_html}</div>", unsafe_allow_html=True)
    if entry_policy.get("exit_only"):
        st.warning(
            f"EXIT-ONLY · {float(entry_policy.get('gross_exposure_percent') or 0.0):.1f}% gross exposure · "
            f"{int(entry_policy.get('open_stock_positions') or 0)} positions. New buys are paused; exits stay active."
        )

    render_daily_decision_report(payload)

    selected_view = st.radio(
        "Mobile navigation",
        ["Home", "Positions", "Orders"],
        horizontal=True,
        label_visibility="collapsed",
        key="mobile_view_selector",
    )

    if selected_view == "Positions":
        st.markdown(
            f"<div class='dq-mobile-section'>Open positions <span>{len(summary['position_rows'])} total</span></div>",
            unsafe_allow_html=True,
        )
        if view.get("account_data_available"):
            _render_mobile_position_cards(summary["position_rows"])
        else:
            _empty_state("Current position data is unavailable.")
    elif selected_view == "Orders":
        st.markdown(
            f"<div class='dq-mobile-section'>Recent orders <span>{len(summary['order_rows'])} shown</span></div>",
            unsafe_allow_html=True,
        )
        _render_mobile_order_cards(summary["order_rows"])
    else:
        st.markdown("<div class='dq-mobile-section'>Stock results <span>completed trades only</span></div>", unsafe_allow_html=True)
        st.markdown(
            "<div class='dq-mobile-stat-grid'>"
            f"<div class='dq-mobile-stat'><span>Realized profit</span><strong>{format_currency(view.get('stock_realized_pl'))}</strong></div>"
            f"<div class='dq-mobile-stat'><span>Closed trades</span><strong>{int(view.get('stock_closed_trade_count') or 0)}</strong></div>"
            f"<div class='dq-mobile-stat'><span>Open positions</span><strong>{account_display['open_positions']}</strong></div>"
            f"<div class='dq-mobile-stat'><span>Last refresh</span><strong>{_safe_text(format_compact_timestamp(datetime.now(timezone.utc).isoformat()).get('time'), 'Now')}</strong></div>"
            "</div>",
            unsafe_allow_html=True,
        )
        st.markdown("<div class='dq-mobile-section'>Largest positions <span>top 3</span></div>", unsafe_allow_html=True)
        if view.get("account_data_available"):
            _render_mobile_position_cards(summary["position_rows"], limit=3)
        else:
            _empty_state("Current position data is unavailable.")
        st.markdown("<div class='dq-mobile-section'>Latest orders <span>top 3</span></div>", unsafe_allow_html=True)
        _render_mobile_order_cards(summary["order_rows"], limit=3)

    st.markdown(
        "<div class='dq-mobile-install'>On iPhone: Share → Add to Home Screen.</div>"
        f"<div class='dq-mobile-back'><a href='{html.escape(MOBILE_DESKTOP_URL, quote=True)}' target='_self'>Open full desktop dashboard</a></div>",
        unsafe_allow_html=True,
    )



def render_sidebar(payload):
    # Version 4 intentionally removes the old control-heavy sidebar. The desk
    # stays on essential pages and refreshes read-only account data automatically.
    st.session_state["dashboard_navigation_scope"] = "Essentials"
    st.session_state["dashboard_mode"] = "Standard Mode"
    st.session_state["dashboard_theme"] = "Ocean Blue"
    st.session_state["dashboard_auto_refresh"] = "30 seconds"
    _refresh_mode_flags()


def render_overview_page(payload, view):
    render_command_center_page(payload, view)


def _build_order_markers(recent_orders):
    buy_points = []
    sell_points = []
    for order in recent_orders or []:
        ts = _parse_iso(order.get("event_timestamp"))
        if ts is None:
            continue
        signal = normalize_signal(order.get("signal", "HOLD"))
        if signal == "BUY":
            buy_points.append(ts.astimezone(CENTRAL_TZ))
        elif signal == "SELL":
            sell_points.append(ts.astimezone(CENTRAL_TZ))
    return buy_points, sell_points


def render_spy_chart(payload, view):
    _render_spy_chart_frame(payload, view)


def render_strategy_page(payload, view):
    st.markdown("<div class='dq-section-tag'>STRATEGY</div>", unsafe_allow_html=True)
    _render_signal_panel(view)
    st.markdown("<div style='height:0.6rem;'></div>", unsafe_allow_html=True)
    _render_spy_chart_frame(payload, view)


def render_account_page(payload, view):
    st.markdown("<div class='dq-section-tag'>PORTFOLIO</div>", unsafe_allow_html=True)
    order_count_by_day = payload.get("order_count_by_day") or []
    orders_today = int((order_count_by_day[-1] if order_count_by_day else {}).get("submitted_count") or 0)
    bot_net_pl = _as_float(view.get("bot_net_pl"), 0.0)
    entry_policy = dict((payload.get("latest_account") or {}).get("portfolio_entry_policy") or {})

    if entry_policy.get("exit_only"):
        st.warning(
            f"Portfolio is EXIT-ONLY: {float(entry_policy.get('gross_exposure_percent') or 0.0):.1f}% gross exposure, "
            f"{int(entry_policy.get('open_stock_positions') or 0)} stock positions, "
            f"{format_currency(entry_policy.get('cash'))} cash. New entries stay blocked while exits reduce exposure."
        )

    acc_cols = st.columns(4)
    _metric_card(acc_cols[0], "Portfolio Value", format_currency(view["portfolio_value"]), "neutral")
    _metric_card(acc_cols[1], "Cash", format_currency(view["cash"]), "neutral")
    _metric_card(acc_cols[2], "Buying Power", format_currency(view["buying_power"]), "neutral")
    _metric_card(acc_cols[3], "Open Positions", int(view.get("open_positions") or 0), "neutral")

    second_row = st.columns(2)
    realized_values = [
        ("Realized Stock P/L", bot_net_pl),
        ("Completed Stock Trades", int(view.get("stock_closed_trade_count") or 0)),
    ]
    for column, (label, value) in zip(second_row, realized_values):
        display = format_currency(value) if label != "Completed Stock Trades" else value
        _metric_card(column, label, display, "buy" if label != "Completed Stock Trades" and value > 0 else "sell" if label != "Completed Stock Trades" and value < 0 else "neutral")

    third_row = st.columns(2)
    _metric_card(third_row[0], "Orders Today", orders_today, "neutral")
    _metric_card(third_row[1], "Account Status", view["account_status"], "healthy" if _is_active_account_status(view["account_status"]) else "warning")
    st.caption("Cumulative result from completed trades only; open-position price changes are excluded.")

    st.markdown("### Portfolio Allocation", unsafe_allow_html=True)
    if go is not None:
        position_value = max(view.get("open_position_value", 0.0), 0.0)
        cash_value = max(view.get("cash", 0.0), 0.0)
        fig = go.Figure(
            data=[
                go.Pie(
                    labels=["Cash", "Open Positions"],
                    values=[cash_value, position_value],
                    hole=0.58,
                    marker={"colors": ["#44a3ff", "#21c46b"]},
                )
            ]
        )
        fig.update_layout(height=320, margin={"l": 10, "r": 10, "t": 10, "b": 10})
        _safe_plotly_chart(fig, "Allocation chart unavailable")

    latest_account = payload.get("latest_account") or {}
    positions = latest_account.get("positions") if isinstance(latest_account, dict) else None
    if isinstance(positions, list) and positions:
        st.markdown("### Open Positions")
        position_rows = []
        now_utc = datetime.now(timezone.utc)
        for position in positions:
            asset_class = str(position.get("asset_class") or "").strip().lower()
            symbol = str(position.get("symbol") or "").strip().upper()
            if "crypto" in asset_class or "option" in asset_class or "/" in symbol:
                continue
            entry_ts = position.get("entry_timestamp")
            hold_seconds = _seconds_since_iso(entry_ts)
            holding_time = "Unknown" if hold_seconds is None else (f"{hold_seconds // 3600}h" if hold_seconds >= 3600 else f"{max(hold_seconds // 60, 0)}m")
            signed_quantity = _as_float(position.get("quantity"), 0.0)
            position_rows.append(
                {
                    "symbol": position.get("symbol"),
                    "asset": "Stock",
                    "direction": "SHORT" if signed_quantity < 0 else "LONG",
                    "quantity": abs(signed_quantity),
                    "entry_price": position.get("average_entry_price"),
                    "current_price": position.get("current_price"),
                    "market_value": position.get("market_value"),
                    "unrealized_p_l": position.get("unrealized_pl"),
                    "strategy": position.get("strategy") or position.get("strategy_id") or "N/A",
                    "quantum_score_entry": position.get("quantum_score_entry") or position.get("entry_quantum_score") or "N/A",
                    "stop": position.get("stop") or position.get("stop_price") or "N/A",
                    "target": position.get("target") or position.get("target_price") or "N/A",
                    "holding_time": holding_time,
                }
            )
        st.dataframe(position_rows)
    else:
        _empty_state("No open paper positions. The bot is waiting for a valid rule-based entry signal.")


def render_risk_page(payload, view):
    st.markdown("<div class='dq-section-tag'>RISK</div>", unsafe_allow_html=True)
    rows = view.get("risk_matrix") or []
    if not rows:
        _empty_state("Risk data is not available right now.")
        return

    def _risk_style(status):
        normalized = str(status or "").strip().lower()
        if normalized == "armed":
            return "dq-risk-armed"
        if normalized == "active":
            return "dq-risk-active"
        if normalized == "triggered":
            return "dq-risk-triggered"
        if normalized == "warning":
            return "dq-risk-warning"
        return "dq-risk-unavailable"

    st.markdown(
        "<div class='dq-panel'><div class='dq-panel-title'>INSTITUTIONAL RISK MATRIX</div><div class='dq-panel-subtitle'>All visible protections remain read only; none of these controls can place an order from the dashboard.</div></div>",
        unsafe_allow_html=True,
    )
    st.markdown("<div class='dq-matrix'>", unsafe_allow_html=True)
    st.markdown("<div class='dq-matrix-head'><div>Safeguard</div><div>Limit</div><div>Current usage</div><div>Status</div><div>Explanation</div></div>", unsafe_allow_html=True)
    for row in rows:
        status = str(row.get("status") or "Unavailable").strip()
        if status.lower() == "healthy":
            status = "Active"
        st.markdown(
            f"<div class='dq-matrix-row'><div class='dq-matrix-cell'>{_safe_text(row.get('safeguard'))}</div><div class='dq-matrix-cell'>{_safe_text(row.get('limit'))}</div><div class='dq-matrix-cell'>{_safe_text(row.get('current_usage'))}</div><div class='dq-matrix-cell'><span class='dq-risk-status {_risk_style(status)}'>{_safe_text(status)}</span></div><div class='dq-matrix-cell'>{_safe_text(row.get('explanation'))}</div></div>",
            unsafe_allow_html=True,
        )
    st.markdown("</div>", unsafe_allow_html=True)


def render_orders_page(payload):
    rows = []
    for order in payload.get("recent_orders") or []:
        asset_class = str(order.get("asset_class") or "").strip().lower()
        symbol = str(order.get("symbol") or "").strip().upper()
        client_order_id = str(order.get("client_order_id") or "").strip().lower()
        if "crypto" in asset_class or "option" in asset_class or "/" in symbol or client_order_id.startswith(("qtb-crypto-", "qtb-option-")):
            continue
        side = str(order.get("side") or order.get("signal") or "").strip().upper()
        rows.append(
            {
                "timestamp": format_timestamp_eastern(order.get("event_timestamp")),
                "symbol": order.get("symbol", "SPY"),
                "side": side if side in {"BUY", "SELL"} else normalize_signal(side),
                "shares": round(abs(_as_float(order.get("filled_quantity") or order.get("quantity"), 0.0)), 4),
                "notional": format_currency(order.get("notional"), "$0.00"),
                "order_type": order.get("order_type") or "market",
                "status": friendly_status_text(order.get("safe_order_status") or order.get("status"), "unknown"),
                "average_fill": format_currency(order.get("average_fill_price"), "$0.00"),
                "realized_profit_loss": format_currency(order.get("realized_profit_loss")) if order.get("realized_profit_loss") is not None else "—",
                "source": friendly_status_text(order.get("source"), "monitoring database"),
                "submitted": bool(_as_bool(order.get("submitted"))),
                "stop_reason": _safe_text(order.get("stop_reason"), "N/A"),
            }
        )
    if not rows:
        st.info("No paper orders yet")
        return

    filter_cols = st.columns(3)
    status_filter = filter_cols[0].selectbox("Status", ["All", "Submitted", "Accepted", "Filled", "Rejected", "Cancelled"], key="orders_status_filter")
    signal_filter = filter_cols[1].selectbox("Side", ["All", "BUY", "HOLD", "SELL"], key="orders_signal_filter")
    date_filter = filter_cols[2].text_input("Date or time contains", "", key="orders_date_filter")

    filtered = rows
    if status_filter != "All":
        filtered = [row for row in filtered if str(row.get("status", "")).strip().lower() == status_filter.lower()]
    if signal_filter != "All":
        filtered = [row for row in filtered if row["side"] == signal_filter]
    if date_filter.strip():
        qd = date_filter.strip().lower()
        filtered = [row for row in filtered if qd in str(row.get("timestamp", "")).lower()]

    if not filtered:
        st.info("No paper orders yet")
        return

    st.dataframe(filtered)


def render_performance_page(payload):
    view = build_dashboard_view_model(payload)
    bot_net_pl = _as_float(view.get("bot_net_pl"), 0.0)
    reconstruction = dict(payload.get("stock_pnl_reconstruction") or {})
    estimated_live_net = _as_float(reconstruction.get("estimated_live_net_pnl"), bot_net_pl)
    estimated_costs = _as_float(reconstruction.get("estimated_execution_costs"), 0.0)

    st.markdown("### BOT PERFORMANCE")
    performance_card = st.columns(3)
    realized_values = [
        ("Realized Stock P/L", bot_net_pl),
        ("Estimated After Live Costs", estimated_live_net),
        ("Completed Stock Trades", int(view.get("stock_closed_trade_count") or 0)),
    ]
    for column, (label, value) in zip(performance_card, realized_values):
        display = format_currency(value) if label != "Completed Stock Trades" else value
        _metric_card(column, label, display, "buy" if label != "Completed Stock Trades" and value > 0 else "sell" if label != "Completed Stock Trades" and value < 0 else "neutral")
    st.caption(
        f"Net result from {int(view.get('closed_trade_count') or 0)} completed trades. "
        "Each completed sell adds its gain or loss. Buys and open positions do not affect this number."
    )
    st.info("This is the bot's locked-in result. Current gains or losses on positions it still owns are intentionally excluded.")
    st.caption(
        f"The estimated-live figure subtracts {format_currency(estimated_costs)} of modeled slippage, sell fees, and short borrow. "
        "It is a conservative research estimate; the realized headline uses actual broker fills."
    )

    strategy_rows = []
    for row in list(reconstruction.get("strategy_scoreboard") or []):
        execution_policy = dict((row or {}).get("execution_policy") or {})
        strategy_rows.append(
            {
                "Strategy": _safe_text((row or {}).get("strategy_id"), "Unknown"),
                "Mode": _safe_text(execution_policy.get("state"), "PROBATION"),
                "Closed": int((row or {}).get("completed_trade_count") or 0),
                "Win rate": format_fraction_percent((row or {}).get("win_rate"), "0.00%"),
                "Actual fill P/L": format_currency((row or {}).get("actual_fill_net_profit")),
                "Estimated costs": format_currency((row or {}).get("estimated_execution_costs")),
                "Estimated live P/L": format_currency((row or {}).get("net_profit")),
                "Profit factor": round(_as_float((row or {}).get("profit_factor"), 0.0), 2),
                "Expectancy": format_currency((row or {}).get("expectancy")),
                "Max drawdown": format_fraction_percent((row or {}).get("maximum_drawdown"), "0.00%"),
            }
        )
    st.markdown("#### Strategy Scoreboard")
    if strategy_rows:
        st.dataframe(strategy_rows)
        st.caption("SHADOW strategies keep generating evidence but cannot submit orders. PROBATION strategies remain capped at 10%; only a positive READY sample can unlock confidence sizing above 10%.")
    else:
        st.info("No completed stock trades are available for the strategy scoreboard yet.")

    review = dict(payload.get("trade_review") or {})
    metrics = dict(review.get("metrics") or {})
    conclusions = dict(review.get("conclusions") or {})
    st.markdown("#### Evidence-Based Trade Review")
    if not int(metrics.get("number_of_trades") or 0):
        st.info(
            "No completed stock trades exist in this account yet. The bot has no realized loss to diagnose, "
            "and open-position movement is not counted as strategy profit or loss."
        )
    else:
        review_cards = st.columns(6)
        review_values = [
            ("Trades", int(metrics.get("number_of_trades") or 0)),
            ("Win Rate", format_percent(_as_float(metrics.get("win_rate"), 0.0) * 100.0, "N/A")),
            ("Expectancy", format_currency(metrics.get("expectancy_per_trade"))),
            ("Profit Factor", "N/A" if metrics.get("profit_factor") is None else round(_as_float(metrics.get("profit_factor")), 2)),
            ("Max Drawdown", format_currency(metrics.get("maximum_drawdown"))),
            ("Longest Loss Streak", int(metrics.get("maximum_consecutive_losses") or 0)),
        ]
        for column, (label, value) in zip(review_cards, review_values):
            _metric_card(column, label, value, "neutral")
        trade_rows = list(review.get("trades") or [])
        gap_rows = [
            row for row in trade_rows
            if _as_float((row or {}).get("stop_execution_slippage"), 0.0) < -0.01
        ]
        if gap_rows:
            st.warning(
                "Some stop exits filled below their planned stop price. A stop can limit when an order "
                "triggers, but its final fill can be worse during a gap or fast market."
            )
            st.dataframe(
                [
                    {
                        "Symbol": row.get("symbol"),
                        "Exit time": row.get("exit_timestamp"),
                        "Exit reason": row.get("exit_classification"),
                        "Planned stop": row.get("planned_stop_price") or row.get("stop_loss"),
                        "Actual exit": row.get("exit_price"),
                        "Extra loss vs stop": format_currency(abs(_as_float(row.get("stop_execution_slippage"), 0.0))),
                        "Actual P/L": format_currency(row.get("actual_profit_loss")),
                    }
                    for row in sorted(
                        gap_rows,
                        key=lambda item: _as_float(item.get("stop_execution_slippage"), 0.0),
                    )[:10]
                ]
            )
        st.dataframe(trade_rows)
        for title, key in (
            ("By Strategy", "by_strategy"),
            ("By Market Regime", "by_market_regime"),
            ("By Symbol", "by_symbol"),
            ("By Time of Day", "by_time_of_day"),
        ):
            rows = list(dict(review.get("breakdowns") or {}).get(key) or [])
            if rows:
                st.markdown(f"##### {title}")
                st.dataframe(rows)
    if not conclusions.get("sample_sufficient"):
        st.warning(
            f"Insufficient sample: {int(metrics.get('number_of_trades') or 0)} completed trades; "
            f"at least {int(conclusions.get('minimum_sample') or 30)} are required before ranking or reallocating strategies."
        )
    missing = list(dict(review.get("data_quality") or {}).get("missing_fields") or [])
    if missing:
        st.caption("Missing historical evidence: " + ", ".join(missing) + ". These fields will populate for newly recorded entries where data is available.")
    st.caption("Risk controls override signals. This report never increases risk to recover a loss and does not auto-disable a strategy from a small sample.")

    comparison = dict(payload.get("performance_comparison") or {})
    st.markdown("#### Backtest vs Paper vs Live")
    comparison_rows = list(comparison.get("rows") or [])
    if comparison_rows:
        st.dataframe(comparison_rows)
        if not comparison.get("comparison_ready"):
            st.warning(
                "The three-way comparison is not decision-ready. Missing artifacts or samples below "
                f"{int(comparison.get('minimum_sample') or 30)} trades remain labeled instead of inferred."
            )
        for flag in list(comparison.get("flags") or []):
            st.caption(str(flag))
        strategy_comparison_rows = list(comparison.get("strategy_rows") or [])
        if strategy_comparison_rows:
            st.markdown("##### Strategy-Level Comparison")
            st.dataframe(strategy_comparison_rows)
    else:
        st.info("No comparable backtest, paper, or live performance artifacts are available yet.")


def render_daily_run_page():
    st.markdown("### DAILY RUN - READ ONLY")
    payload = st.session_state.get("dashboard_research_payload") or {}
    daily_payload = payload.get("daily_runs") or {"db_connected": False, "latest_run": {}, "history": []}
    latest_run = daily_payload.get("latest_run") or {}
    history = list(daily_payload.get("history") or [])
    report = latest_run.get("report") or {}

    cols = st.columns(6)
    _metric_card(cols[0], "Run ID", _safe_text(latest_run.get("run_id"), "N/A"), "neutral")
    _metric_card(cols[1], "Status", _safe_text(latest_run.get("execution_status"), "N/A"), "warning")
    _metric_card(cols[2], "Session", _safe_text(latest_run.get("market_session"), "N/A"), "neutral")
    _metric_card(cols[3], "Candidates", latest_run.get("candidate_count", 0), "neutral")
    _metric_card(cols[4], "Qualified", latest_run.get("qualified_count", 0), "healthy")
    _metric_card(cols[5], "Selected", ", ".join(latest_run.get("selected_symbols") or []), "neutral")

    st.markdown("#### Research Summary")
    st.dataframe(
        [
            {
                "timestamp": latest_run.get("timestamp"),
                "market_status": latest_run.get("market_status"),
                "performance_run_id": latest_run.get("performance_run_id"),
                "paper_validation_run_id": latest_run.get("paper_validation_run_id"),
            }
        ]
    )

    st.markdown("#### Performance Summary")
    st.dataframe([report])

    st.markdown("#### Historical Runs")
    st.dataframe(history)

    if signal_history:
        dist = {"BUY": 0, "HOLD": 0, "SELL": 0}
        for item in signal_history:
            dist[normalize_signal(item.get("generated_signal"))] = dist.get(normalize_signal(item.get("generated_signal")), 0) + 1
        st.subheader("Signal Distribution")
        st.bar_chart(dist)
    else:
        st.info("No signal history yet")

    if order_count_by_day:
        st.subheader("Orders Per Day")
        st.bar_chart({"orders_per_day": [item.get("submitted_count", 0) for item in order_count_by_day]})
    else:
        st.info("No paper orders yet")

    wins = len([x for x in daily_pl if x > 0])
    losses = len([x for x in daily_pl if x < 0])
    if wins + losses >= 3:
        st.subheader("Win/Loss Summary")
        st.write(f"Wins: {wins} | Losses: {losses}")
    else:
        st.info("More paper-trading history is needed before this metric is meaningful.")


def _normalized_account_status(value):
    if value is None:
        return "unknown"
    name = getattr(value, "name", None)
    if isinstance(name, str) and name.strip():
        return name.strip().lower()
    enum_value = getattr(value, "value", None)
    if isinstance(enum_value, str) and enum_value.strip():
        return enum_value.strip().lower()
    text = str(value or "").strip().lower()
    if "." in text:
        text = text.split(".")[-1]
    return text or "unknown"


def _is_active_account_status(value):
    return _normalized_account_status(value) == "active"


def _event_style(level):
    if level == "critical":
        return "error", "❗"
    if level == "warning":
        return "warning", "⚠"
    return "neutral", "●"


def build_activity_timeline(payload, view):
    events = []
    if payload.get("latest_run"):
        events.append({"event": "Worker started", "time": view.get("last_run_timestamp"), "level": "info"})
        if _is_active_account_status(view.get("account_status", "")):
            events.append({"event": "Account authenticated", "time": view.get("last_run_timestamp"), "level": "info"})
        events.append({"event": f"Market checked ({view['market_status']['label']})", "time": view.get("last_run_timestamp"), "level": "info"})
        events.append({"event": f"Signal generated ({view.get('generated_signal', 'HOLD')})", "time": view.get("last_run_timestamp"), "level": "info"})

    for order in (payload.get("recent_orders") or [])[:12]:
        submitted = _as_bool(order.get("submitted"))
        signal = normalize_signal(order.get("signal", "HOLD"))
        status = friendly_status_text(order.get("safe_order_status"), "Unknown")
        if submitted:
            events.append({"event": f"Order submitted ({signal})", "time": format_timestamp_eastern(order.get("event_timestamp")), "level": "info"})
            if str(status).lower() in {"filled", "accepted"}:
                events.append({"event": f"Order {status.lower()}", "time": format_timestamp_eastern(order.get("event_timestamp")), "level": "info"})
        else:
            events.append({"event": f"Order blocked ({_safe_text(order.get('stop_reason'), 'safety block')})", "time": format_timestamp_eastern(order.get("event_timestamp")), "level": "warning"})

    if view.get("review_required"):
        events.append({"event": "Review required", "time": view.get("last_run_timestamp"), "level": "critical"})
    if view.get("latest_safe_error_message"):
        events.append({"event": f"Warning/Error: {_safe_text(view.get('latest_safe_error_message'))}", "time": view.get("last_run_timestamp"), "level": "warning"})
    return events[:24]


def build_activity_feed(payload, view):
    feed = []
    for item in build_activity_timeline(payload, view):
        feed.append(
            {
                "timestamp": item.get("time"),
                "event": item.get("event"),
                "status": item.get("level"),
                "category": "Trading" if "Order" in str(item.get("event", "")) or "Signal" in str(item.get("event", "")) else "Infrastructure",
                "detail": item.get("event"),
            }
        )
    return feed


def render_system_health_page(payload, view):
    cols = st.columns(3)
    _metric_card(cols[0], "Bot Status", view["bot_health"]["label"], view["bot_health"]["style"])
    _metric_card(cols[1], "Database", "Connected" if payload.get("db_connected") else "Disconnected", "healthy" if payload.get("db_connected") else "error")
    _metric_card(cols[2], "Alpaca Paper Authentication", "Active" if _is_active_account_status(view["account_status"]) else view["account_status"], "healthy" if _is_active_account_status(view["account_status"]) else "warning")

    st.markdown("### Bot Activity Timeline")
    events = build_activity_timeline(payload, view)
    if not events:
        _empty_state("No monitoring records available yet")
        return

    for item in events:
        style_key, icon = _event_style(item["level"])
        color = STATUS_COLORS.get(style_key, STATUS_COLORS["neutral"])
        st.markdown(
            f"<div class='dq-timeline-item'><span style='color:{color};font-weight:700;'>{icon}</span> <span class='dq-value'>{_safe_text(item['event'])}</span><div class='dq-label'>{_safe_text(item['time'])}</div></div>",
            unsafe_allow_html=True,
        )


def build_notification_items(payload, view):
    notices = []
    for order in (payload.get("recent_orders") or [])[:25]:
        if _as_bool(order.get("submitted")):
            notices.append({
                "severity": "Info",
                "message": f"Order submitted: {normalize_signal(order.get('signal', 'HOLD'))} {order.get('symbol', 'SPY')} ({friendly_status_text(order.get('safe_order_status'), 'unknown')})",
                "timestamp": format_timestamp_eastern(order.get("event_timestamp")),
            })
        else:
            notices.append({
                "severity": "Warning",
                "message": f"Safety block: {_safe_text(order.get('stop_reason'), 'blocked')}",
                "timestamp": format_timestamp_eastern(order.get("event_timestamp")),
            })

    if view.get("review_required"):
        notices.append({"severity": "Critical", "message": "Review required is active", "timestamp": view.get("last_run_timestamp")})
    if not payload.get("db_connected"):
        notices.append({"severity": "Critical", "message": "Monitoring database disconnected", "timestamp": view.get("last_run_timestamp")})
    if "monitoring" in str(view.get("latest_stop_reason", "")).lower() or "database" in str(view.get("latest_stop_reason", "")).lower():
        notices.append({"severity": "Warning", "message": f"Monitoring warning: {_safe_text(view.get('latest_stop_reason'))}", "timestamp": view.get("last_run_timestamp")})
    if "discord" in str(view.get("latest_stop_reason", "")).lower() or "discord" in str(view.get("latest_safe_error_message", "")).lower():
        notices.append({"severity": "Info", "message": "Discord alert status detected in monitoring logs", "timestamp": view.get("last_run_timestamp")})

    for idx, notice in enumerate(notices):
        notice_id = sanitize_identifier(f"{notice.get('severity', 'info')}-{notice.get('timestamp', '')}-{notice.get('message', '')}-{idx}")
        notice["id"] = notice_id or f"notice-{idx}"

    return notices


def render_notification_center(payload, view):
    st.subheader("Notification Center")
    severity = st.selectbox("Severity", ["All", "Info", "Warning", "Critical"], key="dashboard_alert_severity")
    notices = build_notification_items(payload, view)
    acknowledged = set(st.session_state.get("dashboard_acknowledged_alerts") or [])
    if severity != "All":
        notices = [n for n in notices if n["severity"] == severity]
    if not notices:
        _empty_state("No notifications for the selected severity")
        return
    for idx, notice in enumerate(notices):
        style_key, _ = _event_style(notice["severity"].lower())
        color = STATUS_COLORS.get(style_key, STATUS_COLORS["neutral"])
        cols = st.columns([8, 2])
        with cols[0]:
            marker = "Acknowledged" if notice.get("id") in acknowledged else "New"
            st.markdown(
                f"<div class='dq-card'><span class='dq-alert-pill' style='color:{color};'>{notice['severity']}</span><span class='dq-alert-pill'>{marker}</span><span class='dq-value'>{_safe_text(notice['message'])}</span><div class='dq-label'>{_safe_text(notice['timestamp'])}</div></div>",
                unsafe_allow_html=True,
            )
        with cols[1]:
            if notice.get("id") in acknowledged:
                st.caption("Acknowledged")
            elif st.button("Acknowledge", key=f"ack_alert_{notice.get('id')}_{idx}"):
                acknowledged.add(notice.get("id"))
                st.session_state["dashboard_acknowledged_alerts"] = sorted(acknowledged)
                st.success("Alert acknowledged for this session")


def _component_status(payload, view):
    db_ok = payload.get("db_connected")
    bot_ok = bool(payload.get("latest_run")) and view.get("bot_health", {}).get("style") != "error"
    alpaca_ok = _is_active_account_status(view.get("account_status", ""))
    review_warning = bool(view.get("review_required"))
    status = {
        "GitHub": "healthy",
        "Continuous runner": "healthy" if bot_ok else "warning",
        "Systemd scheduler": "healthy" if payload.get("latest_run") else "warning",
        "Alpaca Paper": "healthy" if alpaca_ok else "warning",
        "Persistent storage": "healthy" if db_ok else "warning",
        "SQLite database": "healthy" if db_ok else "offline",
        "Discord notifications": "warning" if review_warning else "healthy",
        "Streamlit dashboard": "healthy" if db_ok else "warning",
    }
    return status


def render_architecture_page(payload, view):
    st.markdown("<div class='dq-section-tag'>OPERATIONS</div>", unsafe_allow_html=True)
    statuses = _component_status(payload, view)
    nodes = [
        ("GitHub", "Source control and release history", statuses.get("GitHub", "warning")),
        ("Continuous runner", "Primary paper-trading worker", statuses.get("Continuous runner", "warning")),
        ("Systemd scheduler", "Service supervision and restart policy", statuses.get("Systemd scheduler", "warning")),
        ("Persistent storage", "Monitoring and state files on server disk", statuses.get("Persistent storage", "warning")),
        ("Alpaca Paper", "Broker connectivity and auth", statuses.get("Alpaca Paper", "warning")),
        ("SQLite database", "Read-only monitoring database", statuses.get("SQLite database", "warning")),
        ("Discord notifier", "Read-only alert delivery", statuses.get("Discord notifications", "warning")),
        ("Streamlit dashboard", "This command center UI", statuses.get("Streamlit dashboard", "warning")),
    ]

    def _node_style(status):
        normalized = str(status or "").strip().lower()
        if normalized == "healthy":
            return "dq-risk-armed", "Armed"
        if normalized == "warning":
            return "dq-risk-warning", "Warning"
        return "dq-risk-unavailable", "Unavailable"

    st.markdown(
        "<div class='dq-panel'><div class='dq-panel-title'>OPERATIONS MAP</div><div class='dq-panel-subtitle'>The visible stack below shows the read-only operational path; no controls here can place trades.</div></div>",
        unsafe_allow_html=True,
    )
    st.markdown("<div class='dq-ops-map'>", unsafe_allow_html=True)
    for idx, (title, description, status) in enumerate(nodes):
        status_class, status_text = _node_style(status)
        last_class = " last" if (idx % 4) == 3 else ""
        st.markdown(
            f"<div class='dq-ops-node{last_class}'><div class='dq-ops-node-title'>{title}</div><div class='dq-ops-node-meta'>{description}</div><div class='dq-ops-node-status'><span class='dq-risk-status {status_class}'>{status_text}</span></div></div>",
            unsafe_allow_html=True,
        )
    st.markdown("</div>", unsafe_allow_html=True)

    telemetry = build_service_health_telemetry(payload, view)
    st.markdown("### Service Health Telemetry")
    tcols = st.columns(4)
    _metric_card(tcols[0], "Continuous Runner PID", telemetry.get("continuous_runner_pid"), "neutral")
    _metric_card(tcols[1], "Dashboard PID", telemetry.get("dashboard_pid"), "neutral")
    _metric_card(tcols[2], "Service Uptime", telemetry.get("service_uptime"), "neutral")
    _metric_card(tcols[3], "Restart Count", telemetry.get("restart_count"), "warning" if _safe_int(telemetry.get("restart_count"), 0) > 0 else "healthy")

    tcols2 = st.columns(4)
    _metric_card(tcols2[0], "Scan Freshness", telemetry.get("scan_cycle_freshness"), "neutral")
    _metric_card(tcols2[1], "Database", telemetry.get("database_availability"), "healthy" if telemetry.get("database_availability") == "Connected" else "error")
    _metric_card(tcols2[2], "Broker Connectivity", telemetry.get("broker_connectivity"), "healthy" if telemetry.get("broker_connectivity") == "Connected" else "warning")
    _metric_card(tcols2[3], "Recent Error Count", telemetry.get("recent_error_count"), "warning" if _safe_int(telemetry.get("recent_error_count"), 0) > 0 else "healthy")
    render_daily_decision_report(payload)


def render_shadow_exit_trial_scorecard(payload: dict[str, Any]) -> None:
    scorecard = build_shadow_exit_trial_scorecard(payload)
    if not scorecard.get("should_render"):
        return

    def _display_percent(value, default="—"):
        number = _as_float(value, None)
        return default if number is None else f"{number:.1f}%"

    def _display_currency(value):
        return format_currency(value, "—") if value is not None else "—"

    st.markdown("#### Shadow Exit Trial Scorecard — SHADOW ONLY")
    st.warning(
        "SHADOW ONLY — this scorecard compares hypothetical exits with actual outcomes. "
        "It is read-only, cannot place or modify orders, and does not change the live exit policy."
    )

    if not scorecard.get("available"):
        status = str(scorecard.get("status") or "unavailable").replace("_", " ").upper()
        detail = str(scorecard.get("error") or "").strip()
        message = (
            f"Durable shadow-exit ledger status: {status}. "
            "No durable trial counts or outcome evidence are available from this cycle."
        )
        if detail:
            message = f"{message} Ledger detail: {detail}"
        if str(scorecard.get("status") or "").lower() in {"error", "failed", "unavailable"}:
            st.error(message)
        else:
            st.warning(message)
        if scorecard.get("raw_rows"):
            st.caption(
                "Current-cycle Exit Monitor rows are still shown separately below, but they are transient diagnostics "
                "and are not counted as durable trials."
            )
        st.caption(
            "This monitoring checkpoint is informational only and never authorizes live exit enforcement."
        )
        return

    coverage = scorecard.get("coverage_percent")
    mean_delta = scorecard.get("mean_delta_pnl")
    better_rate = scorecard.get("shadow_better_rate_percent")
    censoring_rate = scorecard.get("censoring_rate_percent")

    count_columns = st.columns(7)
    count_metrics = [
        ("Trials", scorecard.get("trial_count", 0), "neutral"),
        ("Open", scorecard.get("open_trial_count", 0), "neutral"),
        ("Activated", scorecard.get("activated_count", 0), "neutral"),
        ("Triggered", scorecard.get("triggered_count", 0), "warning"),
        ("Actual Closed", scorecard.get("actual_closed_count", 0), "neutral"),
        ("Comparable", scorecard.get("comparable_count", 0), "neutral"),
        ("Censored", scorecard.get("censored_count", 0), "warning" if int(scorecard.get("censored_count") or 0) else "healthy"),
    ]
    for column, (label, value, style) in zip(count_columns, count_metrics):
        _metric_card(column, label, value, style)

    outcome_columns = st.columns(7)
    verified_pair = (
        f"{int(scorecard.get('verified_observation_count') or 0)} / "
        f"{int(scorecard.get('unverified_observation_count') or 0)}"
    )
    better_value = f"{int(scorecard.get('shadow_better_count') or 0)} ({_display_percent(better_rate)})"
    outcome_metrics = [
        ("Verified / Unverified", verified_pair, "neutral"),
        (
            "Verified Coverage",
            _display_percent(coverage),
            "healthy" if coverage is not None and float(coverage) >= 90.0 else "warning",
        ),
        (
            "Censoring Rate",
            _display_percent(censoring_rate),
            "healthy" if censoring_rate == 0.0 else "warning",
        ),
        ("Shadow Better", better_value, "healthy" if int(scorecard.get("shadow_better_count") or 0) > 0 else "neutral"),
        ("Mean P/L Delta", _display_currency(mean_delta), "buy" if _as_float(mean_delta, 0.0) > 0 else "sell" if _as_float(mean_delta, 0.0) < 0 else "neutral"),
        ("Avoided Drawdown", _display_currency(scorecard.get("avoided_drawdown")), "healthy"),
        ("Upside Forfeited", _display_currency(scorecard.get("upside_forfeited")), "warning"),
    ]
    for column, (label, value, style) in zip(outcome_columns, outcome_metrics):
        _metric_card(column, label, value, style)

    comparable_count = int(scorecard.get("comparable_count") or 0)
    minimum_count = int(scorecard.get("minimum_comparable_trials") or 30)
    minimum_coverage = float(scorecard.get("minimum_verified_coverage_percent") or 90.0)
    if not scorecard.get("evidence_ready"):
        unmet = []
        if not scorecard.get("comparable_sample_sufficient"):
            unmet.append(f"{comparable_count}/{minimum_count} comparable completed trials")
        if not scorecard.get("coverage_sufficient"):
            unmet.append(f"{_display_percent(coverage)} verified coverage (minimum {minimum_coverage:.0f}%)")
        if not scorecard.get("censoring_accounted"):
            unmet.append("censoring totals are not explicitly accounted for")
        elif not scorecard.get("censoring_consistent"):
            unmet.append("actual-close, comparable, and censored totals are inconsistent")
        elif not scorecard.get("no_hidden_censoring"):
            unmet.append("censored closes are not fully accounted for")
        st.warning(
            "Evidence checkpoint not met: " + "; ".join(unmet) + "."
        )
    else:
        st.caption(
            f"Monitoring checkpoint reached ({comparable_count}/{minimum_count} comparable trials and "
            f"{_display_percent(coverage)} verified coverage; censoring is explicitly accounted for)."
        )
    censored_count = int(scorecard.get("censored_count") or 0)
    if censored_count:
        st.caption(
            f"{censored_count} censored closed trials are reported separately and are not included in "
            "the hypothetical-versus-actual P/L comparison."
        )
    st.caption(
        "Passing this monitoring checkpoint does not establish positive expectancy and never authorizes live exit enforcement; "
        "any policy change still requires separate review and approval."
    )

    strategy_rows = []
    for raw_row in list(scorecard.get("by_strategy") or []):
        row = dict(raw_row or {})
        strategy_coverage = row.get("coverage_percent", row.get("verified_coverage_percent"))
        strategy_mean_delta = row.get("mean_delta_pnl", row.get("mean_pnl_delta"))
        strategy_rows.append(
            {
                "Strategy": _safe_text(row.get("strategy_id") or row.get("strategy"), "Unattributed"),
                "Trials": _safe_int(row.get("trial_count", row.get("total_trials")), 0),
                "Actual Closed": _safe_int(row.get("actual_closed_count"), 0),
                "Comparable": _safe_int(row.get("comparable_count", row.get("completed_count", row.get("completed_trials"))), 0),
                "Censored": _safe_int(row.get("censored_count"), 0),
                "Coverage": _display_percent(strategy_coverage),
                "Shadow Better": _safe_int(row.get("shadow_better_count"), 0),
                "Better Rate": _display_percent(row.get("shadow_better_rate_percent", row.get("shadow_better_rate"))),
                "Mean P/L Delta": _display_currency(strategy_mean_delta),
            }
        )
    if strategy_rows:
        st.markdown("##### By Strategy — SHADOW ONLY")
        st.dataframe(strategy_rows)


def render_scanner_candidate_panel(payload):
    st.markdown("### Scanner / Candidate Panel")
    scanner = payload.get("latest_scanner_run") or {}
    top_rows = payload.get("top_scanner_results") or []
    rejection_rows = payload.get("scanner_rejections") or []
    sector_rows = payload.get("scanner_sector_distribution") or []
    funnel = dict(scanner.get("candidate_funnel") or {})
    exit_shadow = list(payload.get("live_exit_shadow") or [])
    exit_actions = list(payload.get("live_exit_actions") or [])
    event_risk_reviews = list(payload.get("event_risk_reviews") or [])
    premarket_gap_shadow = list(payload.get("premarket_gap_shadow") or [])

    cols = st.columns(5)
    _metric_card(cols[0], "Last Scan", format_timestamp_eastern(scanner.get("completed_at")), "neutral")
    _metric_card(cols[1], "Universe Size", int(scanner.get("symbol_count") or 0), "neutral")
    _metric_card(cols[2], "Symbols Scanned", int(scanner.get("success_count") or 0), "neutral")
    _metric_card(cols[3], "Eligible Candidates", int(scanner.get("eligible_count") or 0), "healthy")
    _metric_card(cols[4], "Errors", int(scanner.get("error_count") or 0), "warning" if int(scanner.get("error_count") or 0) > 0 else "healthy")

    if top_rows:
        normalized_top = []
        for row in top_rows[:20]:
            normalized_top.append(
                {
                    "symbol": row.get("symbol"),
                    "quantum_score": row.get("overall_score"),
                    "strategy_ids": row.get("reasons_json") or "N/A",
                    "sector": row.get("sector") or "N/A",
                    "confidence": row.get("confidence"),
                    "rejection_reason": "",
                }
            )
        st.markdown("#### Top 20 Quantum Scores")
        st.dataframe(normalized_top)
    else:
        st.info("No scanner candidates available.")

    if rejection_rows:
        rej = []
        for row in rejection_rows:
            rej.append(
                {
                    "symbol": row.get("symbol"),
                    "rejection_reason": _safe_text(
                        row.get("reason")
                        or row.get("rejection_reason")
                        or row.get("rejection_reasons_json"),
                        "N/A",
                    ),
                    "count": row.get("count") or 1,
                    "strategy_score": row.get("best_strategy_score"),
                    "confidence": row.get("best_confidence"),
                }
            )
        st.markdown("#### Rejection Reasons")
        st.dataframe(rej)

    if funnel:
        st.caption(
            "Live selection funnel: "
            f"{int(funnel.get('evaluated_count') or 0)} evaluated · "
            f"selected {str(funnel.get('selected_symbol') or 'none')}"
        )
        rejection_counts = dict(funnel.get("rejection_counts") or {})
        if rejection_counts:
            st.markdown("#### Live Selection Rejections")
            st.dataframe(
                [
                    {"Reason": str(reason).replace("_", " "), "Candidates": _safe_int(count, 0)}
                    for reason, count in sorted(
                        rejection_counts.items(),
                        key=lambda item: (-_safe_int(item[1], 0), str(item[0])),
                    )
                ]
            )
            st.caption("These are the runner's recorded reasons for passing on candidates; they do not change trade rules.")

    render_shadow_exit_trial_scorecard(payload)

    if exit_actions:
        st.markdown("#### Live Profit Protection Actions")
        st.caption(
            "Only verified Alpaca bracket stops may be tightened. The bot cannot loosen a stop "
            "or remove the original broker protection."
        )
        st.dataframe(
            [
                {
                    "Symbol": row.get("symbol") or "—",
                    "Status": row.get("status") or "unknown",
                    "Reason": friendly_action_reason(row.get("reason")),
                    "Old Stop": row.get("previous_stop_price"),
                    "New Stop": row.get("new_stop_price"),
                    "Changed": bool(row.get("orders_changed")),
                }
                for row in exit_actions
            ]
        )

    if exit_shadow:
        st.markdown("#### Exit Monitor (Shadow Only)")
        st.caption(
            "These rows remain the diagnostic evidence stream. Any active stop change is shown separately "
            "above; broker-hosted protective orders remain in control."
        )
        st.dataframe(build_public_shadow_exit_rows(exit_shadow))

    if event_risk_reviews:
        st.markdown("#### Event-Risk Gate")
        st.caption(
            "Recent objective event headlines can block a new entry. Held positions are review-only; "
            "this panel never changes a broker order."
        )
        st.dataframe(
            [
                {
                    "Symbol": row.get("symbol") or "—",
                    "Mode": row.get("mode") or row.get("status") or "unknown",
                    "Categories": ", ".join(row.get("categories") or []),
                    "Recommendation": row.get("recommendation") or "feed unavailable",
                    "Orders Changed": bool(row.get("orders_changed")),
                }
                for row in event_risk_reviews
            ]
        )

    if premarket_gap_shadow:
        st.markdown("#### Premarket Gap Monitor — SHADOW ONLY")
        st.caption(
            "Observation-only warning for held positions. Broker-hosted stops remain authoritative; "
            "the monitor does not trade in extended hours."
        )
        st.dataframe(
            [
                {
                    "Symbol": row.get("symbol") or "—",
                    "Status": row.get("status") or "unknown",
                    "Previous Close": row.get("previous_close"),
                    "Premarket Price": row.get("latest_premarket_price"),
                    "Gap %": row.get("gap_percent"),
                    "Protective Stop": row.get("protective_stop_price"),
                    "Below Stop": bool(row.get("below_protective_stop")),
                    "Recommendation": row.get("recommendation") or "unavailable",
                    "Orders Changed": bool(row.get("orders_changed")),
                }
                for row in premarket_gap_shadow
            ]
        )

    if sector_rows:
        st.markdown("#### Sector Breakdown")
        st.dataframe(sector_rows)


render_operations_page = render_architecture_page
render_alerts_page = render_notification_center


def render_mission_control_summary(view):
    summary = view.get("mission_summary", {})
    st.markdown("### Daily Mission-Control Summary")
    cols = st.columns(4)
    _metric_card(cols[0], "Runs Completed Today", summary.get("runs_completed", 0), "neutral")
    counts = summary.get("signal_counts", {"BUY": 0, "HOLD": 0, "SELL": 0})
    _metric_card(cols[1], "BUY / HOLD / SELL", f"{counts.get('BUY', 0)} / {counts.get('HOLD', 0)} / {counts.get('SELL', 0)}", "neutral")
    _metric_card(cols[2], "Submitted / Blocked", f"{summary.get('submitted_orders', 0)} / {summary.get('blocked_orders', 0)}", "warning")
    _metric_card(cols[3], "Remaining Order Capacity", summary.get("remaining_order_capacity", 0), "warning")

    st.caption(f"Daily notional used: {format_currency(summary.get('daily_notional_used', 0.0))} | Latest stop reason: {_safe_text(summary.get('latest_stop_reason', 'N/A'))}")
    capacity_ratio = (MAX_DAILY_ORDERS - summary.get("remaining_order_capacity", 0)) / max(MAX_DAILY_ORDERS, 1)
    st.progress(min(max(capacity_ratio, 0.0), 1.0))


def render_achievement_milestones(payload):
    st.markdown("### Achievement Milestones")
    has_run = bool(payload.get("recent_runs"))
    has_auth = any(_is_active_account_status((payload.get("latest_account") or {}).get("account_status", "")) for _ in [0])
    has_state = bool(payload.get("latest_run"))
    has_record = bool(payload.get("signal_history"))
    has_order = any(_as_bool(o.get("submitted")) for o in (payload.get("recent_orders") or []))
    has_week = len(payload.get("order_count_by_day") or []) >= 5

    milestones = [
        ("First successful cloud run", has_run),
        ("First authenticated Alpaca connection", has_auth),
        ("First persisted state load", has_state),
        ("First dashboard record", has_record),
        ("First paper order", has_order),
        ("First completed market week", has_week),
    ]
    cols = st.columns(3)
    for idx, (label, done) in enumerate(milestones):
        style = "healthy" if done else "neutral"
        marker = "Unlocked" if done else "Pending"
        _metric_card(cols[idx % 3], label, marker, style)


def render_system_health_page(payload, view):
    cols = st.columns(3)
    _metric_card(cols[0], "Bot Status", view["bot_health"]["label"], view["bot_health"]["style"])
    _metric_card(cols[1], "Database", "Connected" if payload.get("db_connected") else "Disconnected", "healthy" if payload.get("db_connected") else "error")
    _metric_card(cols[2], "Review Required", "Yes" if view["review_required"] else "No", "error" if view["review_required"] else "healthy")

    st.markdown("### Latest Diagnostics")
    st.markdown(f"- Last successful run: {_safe_text(view['last_successful_run'])}")
    st.markdown(f"- Latest safe error: {_safe_text(view['latest_safe_error_message'] or 'None')}")
    st.markdown(f"- Market-data freshness: {_safe_text(view['latest_market_data_timestamp'])}")

    st.markdown("### Bot Activity Timeline")
    events = build_activity_timeline(payload, view)
    if not events:
        _empty_state("No monitoring records available yet")
        return
    for item in events:
        style_key, icon = _event_style(item["level"])
        color = STATUS_COLORS.get(style_key, STATUS_COLORS["neutral"])
        st.markdown(
            f"<div class='dq-timeline-item'><span style='color:{color};font-weight:700;'>{icon}</span> <span class='dq-value'>{_safe_text(item['event'])}</span><div class='dq-label'>{_safe_text(item['time'])}</div></div>",
            unsafe_allow_html=True,
        )


def render_research_page():
    payload_root = st.session_state.get("dashboard_root_payload") or {}
    render_scanner_candidate_panel(payload_root)

    st.markdown("### RESEARCH JOURNAL — READ ONLY")
    payload = st.session_state.get("dashboard_research_payload") or {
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
                "benchmark_symbol": BENCHMARK_SYMBOL,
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
    }
    analytics = payload.get("research_analytics") or {}
    latest_run = payload.get("latest_research_run") or {}
    recent_runs = list(payload.get("recent_research_runs") or [])
    selected_run_id = payload.get("selected_research_run_id") or latest_run.get("research_run_id") or ""
    if recent_runs:
        run_options = [run.get("research_run_id") for run in recent_runs if run.get("research_run_id")]
        if run_options:
            default_index = run_options.index(selected_run_id) if selected_run_id in run_options else 0
            selected_run_id = st.selectbox("Select research scan", run_options, index=default_index)
            if selected_run_id != payload.get("selected_research_run_id"):
                payload = load_research_summary(os.getenv("DATABASE_URL"), selected_run_id=selected_run_id)
                st.session_state["dashboard_research_payload"] = payload
                analytics = payload.get("research_analytics") or {}
                latest_run = payload.get("latest_research_run") or {}

    top_cols = st.columns(6)
    _metric_card(top_cols[0], "Stored Scans", analytics.get("total_research_runs", 0), "neutral")
    _metric_card(top_cols[1], "Stored Candidates", analytics.get("total_candidate_observations", 0), "neutral")
    _metric_card(top_cols[2], "Avg Score", f"{float(analytics.get('average_overall_score', 0.0)):.1f}", "healthy")
    _metric_card(top_cols[3], "Avg Confidence", f"{float(analytics.get('average_confidence', 0.0)):.1f}", "healthy")
    _metric_card(top_cols[4], "Avg Cand/Run", f"{float(analytics.get('average_candidates_per_run', 0.0)):.1f}", "warning")
    _metric_card(top_cols[5], "Latest Scan", _safe_text(latest_run.get("completed_at") or latest_run.get("started_at"), "N/A"), "neutral")

    st.markdown("### Latest Research Run")
    latest_cols = st.columns(4)
    _metric_card(latest_cols[0], "Benchmark", _safe_text(latest_run.get("benchmark_symbol"), "N/A"), "neutral")
    _metric_card(latest_cols[1], "Market Regime", _safe_text(latest_run.get("market_regime"), "unknown"), "neutral")
    _metric_card(latest_cols[2], "Universe Size", latest_run.get("universe_size", 0), "neutral")
    _metric_card(latest_cols[3], "Duration (s)", f"{float(latest_run.get('scanner_duration_seconds', 0.0)):.2f}", "warning")

    detail_cols = st.columns(4)
    _metric_card(detail_cols[0], "Eligible", latest_run.get("eligible_count", 0), "healthy")
    _metric_card(detail_cols[1], "Rejected", latest_run.get("rejected_count", 0), "warning")
    _metric_card(detail_cols[2], "Errors", latest_run.get("error_count", 0), "sell")
    _metric_card(detail_cols[3], "Data Source", _safe_text(latest_run.get("data_source"), "N/A"), "neutral")

    st.markdown("### Recent Scans")
    if recent_runs:
        st.dataframe(recent_runs)
    else:
        st.info("No research scans stored yet.")

    st.markdown("### Candidate Table")
    candidates = list(payload.get("selected_research_candidates") or [])
    candidate_rows = [
        {
            "rank": row.get("rank"),
            "symbol": row.get("symbol"),
            "sector": row.get("sector"),
            "signal": row.get("signal"),
            "score": row.get("overall_score"),
            "confidence": row.get("confidence"),
            "trend": row.get("trend_score"),
            "momentum": row.get("momentum_score"),
            "volume": row.get("volume_score"),
            "volatility": row.get("volatility_score"),
            "risk_quality": row.get("risk_quality_score"),
        }
        for row in candidates
    ]
    if candidate_rows:
        st.dataframe(candidate_rows[:100])
    else:
        st.info("No candidates available for the selected research scan.")

    st.markdown("### Quantum Score Engine")
    quantum_payload = payload.get("quantum_score") or {}
    quantum_top = list(quantum_payload.get("top_candidates") or [])
    latest_quantum_run = dict(quantum_payload.get("latest_run") or {})
    quantum_selected = dict(quantum_payload.get("selected_candidate") or {})
    quantum_details = dict(quantum_payload.get("candidate_details") or {})

    quantum_cols = st.columns(4)
    _metric_card(quantum_cols[0], "Score Version", _safe_text(latest_quantum_run.get("score_version"), "N/A"), "neutral")
    _metric_card(quantum_cols[1], "Scored Symbols", latest_quantum_run.get("symbol_count", 0), "neutral")
    _metric_card(quantum_cols[2], "Eligible", latest_quantum_run.get("eligible_count", 0), "healthy")
    _metric_card(quantum_cols[3], "Selected", _safe_text(quantum_selected.get("symbol"), "N/A"), "warning")

    if quantum_top:
        rank_rows = [
            {
                "rank": row.get("rank"),
                "symbol": row.get("symbol"),
                "final_score": row.get("final_score"),
                "data_quality": row.get("data_quality_status"),
                "market_regime": row.get("market_regime"),
                "risk_reward_ratio": row.get("risk_reward_ratio"),
                "is_selected": bool(row.get("is_selected")),
            }
            for row in quantum_top
        ]
        st.dataframe(rank_rows[:50])

        symbol_options = [str(row.get("symbol") or "") for row in quantum_top if row.get("symbol")]
        if symbol_options:
            selected_symbol = st.selectbox("Quantum symbol drill-down", symbol_options, index=0)
            selected_row = next((row for row in quantum_top if str(row.get("symbol") or "") == selected_symbol), quantum_top[0])
            st.markdown("#### Quantum Drill-down")
            st.markdown(f"- Symbol: {_safe_text(selected_row.get('symbol'))}")
            st.markdown(f"- Final score: {_safe_text(selected_row.get('final_score'))}")
            st.markdown(f"- Data quality: {_safe_text(selected_row.get('data_quality_status'))}")
            st.markdown(f"- Rejection reasons: {_safe_text(', '.join(selected_row.get('rejection_reasons') or []) or 'None')}")
            st.markdown(f"- Warnings: {_safe_text('; '.join(selected_row.get('warnings') or []) or 'None')}")

            component_rows = list(quantum_details.get("components") or [])
            strategy_rows = list(quantum_details.get("strategy_scores") or [])
            if component_rows:
                st.markdown("##### Component Contributions")
                st.dataframe(component_rows)
            if strategy_rows:
                st.markdown("##### Strategy-specific Scores")
                st.dataframe(strategy_rows)
    else:
        st.info("No quantum-score records available yet.")

    st.markdown("### Analytics")
    analytics_cols = st.columns(3)
    _metric_card(analytics_cols[0], "Score Distribution", len(analytics.get("score_distribution", [])), "neutral")
    _metric_card(analytics_cols[1], "Confidence Distribution", len(analytics.get("confidence_distribution", [])), "neutral")
    _metric_card(analytics_cols[2], "Top Symbols", len(analytics.get("top_recurring_symbols", [])), "neutral")

    chart_cols = st.columns(2)
    with chart_cols[0]:
        st.dataframe(analytics.get("candidate_count_by_sector") or [])
    with chart_cols[1]:
        st.dataframe(analytics.get("candidate_count_by_regime") or [])

    st.markdown("### Strategy Evaluation")
    evaluation = payload.get("evaluation") or {}
    evaluation_analytics = evaluation.get("evaluation_analytics") or {}
    horizon_keys = list((evaluation_analytics.get("horizons") or {}).keys())
    if not horizon_keys:
        horizon_keys = ["1d", "5d", "10d", "20d"]
    selected_horizon = evaluation.get("selected_horizon") or horizon_keys[-1]
    selected_horizon = st.selectbox("Evaluation horizon", horizon_keys, index=horizon_keys.index(selected_horizon) if selected_horizon in horizon_keys else len(horizon_keys) - 1, key="dashboard_evaluation_horizon")
    selected_horizon_metrics = (evaluation_analytics.get("horizons") or {}).get(selected_horizon) or {}

    overview_cols = st.columns(5)
    status_counts = evaluation_analytics.get("status_counts") or {}
    _metric_card(overview_cols[0], "Total Observations", evaluation_analytics.get("total_observations", 0), "neutral")
    _metric_card(overview_cols[1], "Complete Labels", status_counts.get("complete", 0), "healthy")
    _metric_card(overview_cols[2], "Partial Labels", status_counts.get("partial", 0), "warning")
    _metric_card(overview_cols[3], "Pending Labels", status_counts.get("pending", 0), "neutral")
    _metric_card(overview_cols[4], "Unavailable Labels", status_counts.get("unavailable", 0), "sell")

    label_cols = st.columns(4)
    _metric_card(label_cols[0], "Latest Label Attempt", _safe_text(evaluation_analytics.get("latest_attempted_at"), "N/A"), "neutral")
    _metric_card(label_cols[1], "Benchmark", _safe_text(evaluation_analytics.get("benchmark_symbol"), "N/A"), "neutral")
    _metric_card(label_cols[2], "Labeled Candidates", evaluation_analytics.get("labeled_candidates", 0), "healthy")
    _metric_card(label_cols[3], "Data Errors", status_counts.get("data_error", 0), "warning")

    horizon_cols = st.columns(6)
    _metric_card(horizon_cols[0], f"{selected_horizon.upper()} Sample", selected_horizon_metrics.get("sample_size", 0), "neutral")
    _metric_card(horizon_cols[1], "Avg Return", f"{float(selected_horizon_metrics.get('average_raw_return') or 0.0):.4f}", "healthy")
    _metric_card(horizon_cols[2], "Avg Benchmark", f"{float(selected_horizon_metrics.get('average_benchmark_return') or 0.0):.4f}", "neutral")
    _metric_card(horizon_cols[3], "Avg Excess", f"{float(selected_horizon_metrics.get('average_excess_return') or 0.0):.4f}", "healthy")
    _metric_card(horizon_cols[4], "Positive Return", f"{100.0 * float(selected_horizon_metrics.get('positive_return_rate') or 0.0):.1f}%", "healthy")
    _metric_card(horizon_cols[5], "Positive Excess", f"{100.0 * float(selected_horizon_metrics.get('positive_excess_return_rate') or 0.0):.1f}%", "healthy")

    evaluation_tables = st.columns(2)
    with evaluation_tables[0]:
        st.markdown("#### Score Analysis")
        st.dataframe((evaluation_analytics.get("score_buckets") or {}).get(selected_horizon) or [])
        st.markdown("#### Regime Analysis")
        st.dataframe((evaluation_analytics.get("regime_analysis") or {}).get(selected_horizon) or [])
        st.markdown("#### Rank Analysis")
        st.dataframe((evaluation_analytics.get("rank_analysis") or {}).get(selected_horizon) or [])
    with evaluation_tables[1]:
        st.markdown("#### Confidence Analysis")
        st.dataframe((evaluation_analytics.get("confidence_buckets") or {}).get(selected_horizon) or [])
        st.markdown("#### Sector Analysis")
        st.dataframe((evaluation_analytics.get("sector_analysis") or {}).get(selected_horizon) or [])
        st.markdown("#### Signal Analysis")
        st.dataframe((evaluation_analytics.get("signal_analysis") or {}).get(selected_horizon) or [])

    st.markdown("#### Correlations")
    correlation_rows = []
    for key, value in ((evaluation_analytics.get("correlations") or {}).get(selected_horizon) or {}).items():
        if key == "sample_size":
            continue
        correlation_rows.append({"metric": key, "value": value})
    st.dataframe(correlation_rows)

    st.markdown("#### Recurring Symbols")
    recurring_rows = (evaluation_analytics.get("recurring_symbol_analysis") or {}).get(selected_horizon) or []
    st.dataframe(recurring_rows)

    st.markdown("#### Recent Labeled Observations")
    recent_labels = evaluation.get("recent_labeled_observations") or []
    recent_label_rows = [
        {
            "observation_date": row.get("observation_date"),
            "symbol": row.get("symbol"),
            "rank": row.get("rank"),
            "score": row.get("overall_score"),
            "confidence": row.get("confidence"),
            "sector": row.get("sector"),
            "regime": row.get("market_regime"),
            "1d_return": row.get("forward_1d_return"),
            "5d_return": row.get("forward_5d_return"),
            "10d_return": row.get("forward_10d_return"),
            "20d_return": row.get("forward_20d_return"),
            "1d_excess": row.get("forward_1d_excess_return"),
            "5d_excess": row.get("forward_5d_excess_return"),
            "10d_excess": row.get("forward_10d_excess_return"),
            "20d_excess": row.get("forward_20d_excess_return"),
            "label_status": row.get("label_status"),
        }
        for row in recent_labels
    ]
    st.dataframe(recent_label_rows)

    st.markdown("#### Recent Label Failures")
    failure_rows = [
        {
            "observation_date": row.get("observation_date"),
            "symbol": row.get("symbol"),
            "status": row.get("label_status"),
            "error_message": row.get("error_message"),
            "last_attempted_at": row.get("last_attempted_at"),
        }
        for row in (evaluation.get("recent_label_failures") or [])
    ]
    st.dataframe(failure_rows)

    st.markdown("#### Read-only evaluation exports")
    evaluation_export_payload = {
        "analytics": evaluation_analytics,
        "recent_labeled_observations": recent_label_rows,
        "recent_label_failures": failure_rows,
    }
    evaluation_export_blobs = {
        "analytics": json.dumps(evaluation_export_payload["analytics"], indent=2, sort_keys=True),
        "recent_labeled_observations": json.dumps(evaluation_export_payload["recent_labeled_observations"], indent=2, sort_keys=True),
        "recent_label_failures": json.dumps(evaluation_export_payload["recent_label_failures"], indent=2, sort_keys=True),
    }
    if hasattr(st, "download_button"):
        for label, rows, blob, file_name, key in [
            ("Evaluation analytics JSON", recent_label_rows, evaluation_export_blobs["analytics"], "strategy_evaluation_analytics.json", "download_strategy_evaluation_analytics"),
            ("Recent labeled observations JSON", recent_label_rows, evaluation_export_blobs["recent_labeled_observations"], "recent_labeled_observations.json", "download_recent_labeled_observations"),
            ("Recent label failures JSON", failure_rows, evaluation_export_blobs["recent_label_failures"], "recent_label_failures.json", "download_recent_label_failures"),
        ]:
            has_rows = bool(rows)
            if not has_rows:
                st.info(f"No data available for {label}")
            st.download_button(label, blob, file_name=sanitize_identifier(file_name.replace(".json", "")) + ".json", mime="application/json", key=key, disabled=not has_rows)


def render_factor_intelligence_page():
    st.markdown("### FACTOR INTELLIGENCE — READ ONLY")
    payload = st.session_state.get("dashboard_research_payload") or {}
    factor_payload = payload.get("factor_intelligence") or {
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
    }
    latest_run = factor_payload.get("latest_run") or {}
    leaderboard = list(factor_payload.get("leaderboard") or [])
    predictive = list(factor_payload.get("predictive") or [])
    bucket = list(factor_payload.get("bucket") or [])
    stability = list(factor_payload.get("stability") or [])
    regime = list(factor_payload.get("regime") or [])
    redundancy = list(factor_payload.get("redundancy") or [])

    cols = st.columns(6)
    _metric_card(cols[0], "Run ID", _safe_text(latest_run.get("run_id"), "N/A"), "neutral")
    _metric_card(cols[1], "Status", _safe_text(latest_run.get("status"), "unknown"), "warning")
    _metric_card(cols[2], "Date Range", f"{_safe_text(latest_run.get('analysis_start_date'), 'N/A')} -> {_safe_text(latest_run.get('analysis_end_date'), 'N/A')}", "neutral")
    _metric_card(cols[3], "Forward Horizon", latest_run.get("forward_horizon", "N/A"), "neutral")
    _metric_card(cols[4], "Sample Count", latest_run.get("sample_count", 0), "healthy")
    _metric_card(cols[5], "Leaderboard Rows", len(leaderboard), "neutral")

    st.info(_safe_text(factor_payload.get("research_note"), "Historical research analytics only"))
    warnings = factor_payload.get("warnings") or []
    if warnings:
        st.warning(" | ".join(str(item) for item in warnings))

    st.markdown("#### Factor Leaderboard")
    if leaderboard:
        leaderboard_rows = []
        for idx, row in enumerate(leaderboard, start=1):
            leaderboard_rows.append(
                {
                    "rank": idx,
                    "factor": row.get("name") or row.get("factor_id"),
                    "category": row.get("category"),
                    "version": row.get("factor_version"),
                    "overall_research_score": row.get("overall_research_score"),
                    "predictive_score": row.get("predictive_score"),
                    "stability_score": row.get("stability_score"),
                    "regime_score": row.get("regime_score"),
                    "sample_count": row.get("sample_count"),
                    "confidence": row.get("confidence_classification"),
                    "warning_count": len(row.get("warnings") or []),
                }
            )
        st.dataframe(leaderboard_rows)
    else:
        st.info("No completed factor intelligence run found yet.")

    st.markdown("#### Predictive Power")
    st.dataframe(predictive)
    st.markdown("#### Bucket / Decile Analysis")
    st.dataframe(bucket)
    st.markdown("#### Walk-Forward Stability")
    st.dataframe(stability)
    st.markdown("#### Regime Comparison")
    st.dataframe(regime)
    st.markdown("#### Redundancy Matrix")
    st.dataframe(redundancy)

    if leaderboard:
        selected_factor = st.selectbox("Factor detail", [f"{row.get('factor_id')}:{row.get('factor_version')}" for row in leaderboard], key="dashboard_factor_intelligence_factor")
        target = next((row for row in leaderboard if f"{row.get('factor_id')}:{row.get('factor_version')}" == selected_factor), {})
        st.markdown("#### Explanation Panel")
        st.dataframe(
            {
                "strongest_evidence": target.get("strongest_evidence") or [],
                "weakest_evidence": target.get("weakest_evidence") or [],
                "warnings": target.get("warnings") or [],
            }
        )

    if hasattr(st, "download_button"):
        export_payload = {
            "latest_run": latest_run,
            "leaderboard": leaderboard,
            "predictive": predictive,
            "bucket": bucket,
            "stability": stability,
            "regime": regime,
            "redundancy": redundancy,
            "warnings": warnings,
        }
        export_blob = json.dumps(export_payload, indent=2, sort_keys=True)
        st.download_button(
            "Factor intelligence JSON",
            export_blob,
            file_name=sanitize_identifier("factor_intelligence_dashboard") + ".json",
            mime="application/json",
            key="download_factor_intelligence_dashboard",
            disabled=not bool(leaderboard or predictive),
        )


def render_self_improving_page():
    st.markdown("### SELF-IMPROVING INTELLIGENCE — REVIEW ONLY")
    st.warning("PAPER DRY RUN — REVIEW ONLY. No orders are submitted from this dashboard.")
    payload = st.session_state.get("dashboard_research_payload") or {}
    intel = payload.get("self_improving") or {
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
    }

    top = st.columns(6)
    _metric_card(top[0], "DB", "Connected" if intel.get("db_connected") else "Disconnected", "healthy" if intel.get("db_connected") else "error")
    _metric_card(top[1], "Trade Memory", len(intel.get("trade_memory") or []), "neutral")
    _metric_card(top[2], "Leaderboard Rows", len(intel.get("strategy_leaderboard") or []), "neutral")
    _metric_card(top[3], "Regime", _safe_text((intel.get("latest_regime") or {}).get("regime_id"), "N/A"), "warning")
    _metric_card(top[4], "Factor Rows", len(intel.get("factor_effectiveness") or []), "neutral")
    _metric_card(top[5], "Allocation Recos", len(intel.get("allocation_recommendations") or []), "healthy")

    st.info("Recommendation-only mode. No automatic strategy-state, weight, or allocation changes are executed from this view.")

    portfolio_payload = dict(intel.get("portfolio_intelligence") or {})
    allocation_run = dict(portfolio_payload.get("run") or {})
    portfolio_recommendations = list(portfolio_payload.get("recommendations") or [])
    portfolio_exposures = list(portfolio_payload.get("exposures") or [])
    portfolio_reports = list(portfolio_payload.get("reports") or [])
    summary_payload = {}
    if portfolio_reports:
        summary_payload = dict(portfolio_reports[0].get("payload") or {})

    selected_rows = [row for row in portfolio_recommendations if bool(row.get("selected"))]
    rejected_rows = [row for row in portfolio_recommendations if not bool(row.get("selected"))]
    sector_rows = [row for row in portfolio_exposures if str(row.get("exposure_type") or "") == "sector"]
    strategy_rows = [row for row in portfolio_exposures if str(row.get("exposure_type") or "") == "strategy"]

    st.markdown("#### Proposed Portfolio")
    if selected_rows:
        st.dataframe(selected_rows)
    else:
        st.info("No proposed allocations available yet.")

    st.markdown("#### Current vs Proposed Allocation")
    if selected_rows or rejected_rows:
        compare_rows = []
        for row in selected_rows + rejected_rows:
            compare_rows.append(
                {
                    "symbol": row.get("symbol"),
                    "current_allocation_pct": row.get("current_allocation_pct") or row.get("current_weight") or 0.0,
                    "proposed_allocation_pct": row.get("target_allocation_pct") or 0.0,
                    "selected": bool(row.get("selected")),
                    "target_allocation_pct": row.get("target_allocation_pct"),
                    "target_notional": row.get("target_notional"),
                    "proposed_quantity": row.get("proposed_quantity"),
                    "confidence_tier": row.get("confidence_tier"),
                    "rejection_reasons": row.get("rejection_reasons"),
                }
            )
        st.dataframe(compare_rows)
    else:
        st.info("No allocation comparison data available.")

    st.markdown("#### Cash Reserve")
    _metric_card(
        st.columns(1)[0],
        "Cash Reserve",
        format_currency(allocation_run.get("cash_reserve") if allocation_run else summary_payload.get("cash_reserve")),
        "neutral",
    )

    st.markdown("#### Sector Exposure")
    if sector_rows:
        st.dataframe(sector_rows)
    else:
        st.info("No sector exposure snapshot available.")

    st.markdown("#### Strategy Exposure")
    if strategy_rows:
        st.dataframe(strategy_rows)
    else:
        st.info("No strategy exposure snapshot available.")

    st.markdown("#### Correlation Matrix")
    correlation_summary = dict(summary_payload.get("correlation_summary") or {})
    pair_details = list(correlation_summary.get("pair_details") or [])
    if pair_details:
        st.dataframe(pair_details)
    else:
        st.info("Correlation matrix unavailable or insufficient historical overlap.")

    st.markdown("#### Diversification Score")
    _metric_card(
        st.columns(1)[0],
        "Diversification",
        f"{_as_float(allocation_run.get('diversification_score') if allocation_run else summary_payload.get('diversification_score'), 0.0):.2f}",
        "healthy",
    )

    st.markdown("#### Portfolio Risk Score")
    _metric_card(
        st.columns(1)[0],
        "Portfolio Risk",
        f"{_as_float(allocation_run.get('portfolio_risk_score') if allocation_run else summary_payload.get('portfolio_risk_score'), 0.0):.2f}",
        "warning",
    )

    st.markdown("#### Allocation Warnings")
    warnings = list(summary_payload.get("top_warnings") or [])
    if warnings:
        st.dataframe([{"warning": item} for item in warnings])
    else:
        st.info("No allocation warnings recorded.")

    st.markdown("#### Review-Only Recommendations")
    recos = list(summary_payload.get("recommendations") or [])
    if recos:
        st.dataframe([{"recommendation": item} for item in recos])
    else:
        st.info("No review recommendations available.")

    st.markdown("#### Strategy Leaderboard")
    st.dataframe(intel.get("strategy_leaderboard") or [])

    st.markdown("#### Latest Market Regime")
    st.dataframe([intel.get("latest_regime") or {}])

    st.markdown("#### Strategy-Regime Compatibility")
    st.dataframe(intel.get("strategy_regime_matrix") or [])

    st.markdown("#### Factor Effectiveness")
    st.dataframe(intel.get("factor_effectiveness") or [])

    st.markdown("#### Allocation Recommendations")
    st.dataframe(intel.get("allocation_recommendations") or [])

    st.markdown("#### Strategy-State Recommendations")
    st.dataframe(intel.get("strategy_state_recommendations") or [])

    st.markdown("#### Weight-Change Recommendations")
    st.dataframe(intel.get("weight_change_recommendations") or [])

    st.markdown("#### Daily Report Snapshot")
    st.dataframe([intel.get("daily_report") or {}])

    st.markdown("#### Weekly Report Snapshot")
    st.dataframe([intel.get("weekly_report") or {}])

    if hasattr(st, "download_button"):
        export_blob = json.dumps(intel, indent=2, sort_keys=True)
        st.download_button(
            "Self-improving intelligence JSON",
            export_blob,
            file_name=sanitize_identifier("self_improving_intelligence_dashboard") + ".json",
            mime="application/json",
            key="download_self_improving_intelligence_dashboard",
            disabled=not bool(intel.get("db_connected")),
        )

def render_dashboard(database_url: str | None = None):
    if st is None:
        raise RuntimeError("streamlit is required to run the dashboard")

    enforce_dashboard_mode(
        os.getenv("TRADING_MODE", "PAPER"),
        live_dashboard_mode=_as_bool(os.getenv("LIVE_DASHBOARD_MODE", "false")),
    )
    st.set_page_config(
        page_title="DEAL QUANT COMMAND CENTER",
        page_icon="📈",
        layout="wide",
        initial_sidebar_state="collapsed",
    )

    initialize_dashboard_session_state()
    _refresh_mode_flags()

    if st.session_state.pop("dashboard_password_clear_requested", False):
        st.session_state.pop("dashboard_password_input", None)

    apply_dashboard_css(st.session_state.get("dashboard_theme", "Aurora"))

    if dashboard_app_auth_required():
        expected_password = os.getenv("DASHBOARD_PASSWORD", "")
        if not _ensure_authenticated(expected_password):
            st.stop()

    if st.session_state.get("dashboard_force_refresh"):
        clear_dashboard_cache()
        st.session_state["dashboard_force_refresh"] = False

    try:
        with st.spinner("Loading command center..."):
            # LIVE balances and fills must never be served from Streamlit's
            # shared data cache. A stale cached account can hide filled stops
            # and present closed positions as still open. PAPER/research views
            # retain the small cache because they are not execution-critical.
            if _as_bool(os.getenv("LIVE_DASHBOARD_MODE", "false")):
                payload = _fetch_payload_uncached(database_url or os.getenv("DATABASE_URL"))
            else:
                payload = _cached_payload(database_url or os.getenv("DATABASE_URL"))
        st.session_state["dashboard_last_db_refresh"] = datetime.now(timezone.utc).isoformat()
    except Exception as exc:
        st.info(f"Dashboard data unavailable right now: {_safe_text(exc, 'temporary data error')}")
        payload = {
            "db_connected": False,
            "latest_run": {},
            "latest_success": {},
            "latest_signal": {},
            "latest_account": {},
            "recent_runs": [],
            "recent_orders": [],
            "portfolio_history": [],
            "signal_history": [],
            "order_count_by_day": [],
        }

    view = build_dashboard_view_model(payload)
    st.session_state["dashboard_last_refresh"] = datetime.now(timezone.utc).isoformat()
    st.session_state["dashboard_export_payload"] = {
        "activity": build_activity_feed(payload, view),
        "signals": payload.get("signal_history") or [],
        "orders": payload.get("recent_orders") or [],
        "health": [{"component": component, "status": status, "timestamp": view.get("last_run_timestamp"), "reason": "Read only"} for component, status in _component_status(payload, view).items()],
        "performance": [{"metric": "portfolio_value", "value": view.get("portfolio_value")}, {"metric": "today_pl", "value": view.get("today_pl")}, {"metric": "bot_net_pl", "value": view.get("bot_net_pl")}],
    }
    st.session_state["dashboard_research_payload"] = payload.get("research") or {}
    st.session_state["dashboard_root_payload"] = payload

    if mobile_dashboard_requested():
        if st_autorefresh is not None:
            st_autorefresh(interval=30 * 1000, key="mobile_dashboard_auto_refresh_tick")
        _render_with_error_guard("Mobile command center", render_mobile_command_center, payload, view)
        return

    render_sidebar(payload)
    apply_dashboard_css(st.session_state.get("dashboard_theme", "Aurora"))

    refresh_mapping = {
        "Off": 0,
        "30 seconds": 30,
        "60 seconds": 60,
        "5 minutes": 300,
    }
    refresh_seconds = refresh_mapping.get(st.session_state.get("dashboard_auto_refresh", "Off"), 0)
    if refresh_seconds > 0 and st_autorefresh is not None:
        st_autorefresh(interval=refresh_seconds * 1000, key="dashboard_auto_refresh_tick")

    _render_with_error_guard("Header", render_header, payload, view)
    available_pages = PAGE_OPTIONS if st.session_state.get("dashboard_navigation_scope") == "All pages" else PRIMARY_PAGE_OPTIONS
    selected_page = _render_navigation(available_pages)
    st.session_state["dashboard_page"] = selected_page

    page_renderers = {
        "Overview": render_overview_page,
        "Strategy": render_strategy_page,
        "Risk": render_risk_page,
        "Portfolio": render_account_page,
        "Orders": render_orders_page,
        "Performance": render_performance_page,
        "Operations": render_operations_page,
        "LIVE Readiness": render_live_readiness_page,
        "Alerts": render_alerts_page,
        "Research": render_research_page,
        "Factor Attribution": render_factor_attribution_page,
        "Factor Intelligence": render_factor_intelligence_page,
        "Self-Improving": render_self_improving_page,
        "Walk-Forward Validation": render_walk_forward_validation_page,
        "Portfolio Research": render_portfolio_research_page,
        "Strategy Laboratory": render_strategy_laboratory_page,
        "Paper Validation": render_paper_validation_page,
        "Daily Run": render_daily_run_page,
    }
    page_renderer = page_renderers.get(selected_page, render_overview_page)
    if selected_page in {"Research", "Factor Attribution", "Factor Intelligence", "Self-Improving", "Walk-Forward Validation", "Portfolio Research", "Strategy Laboratory", "Paper Validation", "Daily Run"}:
        _render_with_error_guard("Research", page_renderer)
    elif selected_page in {"Orders", "Performance"}:
        _render_with_error_guard(selected_page, page_renderer, payload)
    else:
        _render_with_error_guard(selected_page, page_renderer, payload, view)


def main():
    render_dashboard()


if __name__ == "__main__":
    main()


