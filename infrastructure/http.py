"""Bounded reusable sessions; a Session is never shared concurrently."""
from contextlib import contextmanager
from queue import LifoQueue, Empty
from threading import Lock
import requests


class SessionPool:
    def __init__(self, size=8, factory=requests.Session):
        if size < 1:
            raise ValueError('size must be positive')
        self._idle = LifoQueue(size)
        for _ in range(size):
            self._idle.put(None)
        self._factory = factory
        self._closed = False
        self._lock = Lock()

    @contextmanager
    def session(self, wait=12):
        with self._lock:
            if self._closed:
                raise RuntimeError('HTTP pool is closed')
        try:
            session = self._idle.get(timeout=wait)
        except Empty:
            raise requests.Timeout('等待网络连接超时') from None
        try:
            if session is None:
                session = self._factory()
                session.trust_env = False
            yield session
        finally:
            with self._lock:
                if self._closed:
                    if session is not None:
                        session.close()
                else:
                    self._idle.put_nowait(session)

    def close(self):
        with self._lock:
            self._closed = True
            while True:
                try:
                    session = self._idle.get_nowait()
                except Empty:
                    break
                if session is not None:
                    session.close()


market_sessions = SessionPool()
