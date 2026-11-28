"""Desktop risk monitoring, independent of controllers."""
import os
import threading
import time
import logging
import requests
from datetime import datetime, timedelta
from services.notifications import _send_notification
from tools.trading_calendar import MARKET_TZ, RISK_CHECK_TIMES, is_trading_day

def _signal_changes(signals, previous):
    current = {}
    changes = []
    for signal in signals:
        key = (signal["market"], signal["code"])
        prior = previous.get(key)
        if signal["action"] in ("quote_missing", "data_error", "data_insufficient"):
            if prior:
                current[key] = prior
            continue
        if signal["level"] in ("critical", "warning", "opportunity"):
            state = (signal["action"], signal["level"])
            current[key] = state
            if prior != state:
                changes.append(f'{signal["name"]}（{signal["code"]}） {signal["signal"]}')
        elif prior:
            changes.append(f'{signal["name"]}（{signal["code"]}） 提醒解除')
    return current, changes


def start_signal_monitor(stop_event=None):
    """Background thread that checks signals every 30 minutes during trading hours"""
    import threading
    import time

    stop_event = stop_event or threading.Event()

    def monitor_loop():
        last_directions = {}  # {code: direction} for all stocks
        last_slot = None
        while not stop_event.is_set():
            try:
                now = datetime.now(MARKET_TZ)
                slot = now.replace(second=0, microsecond=0)
                if slot.time() in RISK_CHECK_TIMES and slot != last_slot and is_trading_day(slot.date()):
                    last_slot = slot
                    from agents import RiskMonitor
                    monitor = RiskMonitor()
                    signals = monitor.get_signals()

                    last_directions, changes = _signal_changes(signals, last_directions)
                    if changes:
                        message = f"操作信号更新 ({now.strftime('%H:%M')})\n" + "\n".join(changes)
                        _send_notification("DataBoard 操作信号", message)

            except Exception:
                logging.getLogger(__name__).exception("Risk monitor failed")

            # Align with the same market slots as the CLI scheduler.
            stop_event.wait(next_check_delay(datetime.now(MARKET_TZ)))

    t = threading.Thread(target=monitor_loop, daemon=True)
    t.start()
    return t


def next_check_delay(now):
    """Sleep until the next market slot instead of waking every minute."""
    for offset in range(8):
        day = (now + timedelta(days=offset)).date()
        if day.weekday() >= 5:
            continue
        for slot in RISK_CHECK_TIMES:
            candidate = datetime.combine(day, slot, tzinfo=MARKET_TZ)
            if candidate > now:
                return max(1, (candidate - now).total_seconds())
    return 3600
