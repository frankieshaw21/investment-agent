"""Lazy agent lifetime; agent initialization never holds the data write lock."""
from threading import Lock

_lock = Lock()
_executor = None


def get_agent():
    global _executor
    with _lock:
        if _executor is None:
            from agents import create_investment_agent
            _executor = create_investment_agent()
        return _executor


def reset_agent():
    global _executor
    with _lock:
        _executor = None
