"""Thread-safe, capacity-bounded LRU cache with monotonic expiry."""
from collections import OrderedDict
from threading import RLock
from time import monotonic


class TTLCache:
    def __init__(self, maxsize=256, ttl=300, clock=monotonic):
        if maxsize < 1:
            raise ValueError('maxsize must be positive')
        self.maxsize, self.ttl, self.clock = maxsize, ttl, clock
        self._entries = OrderedDict()
        self._lock = RLock()

    def get(self, key, default=None):
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return default
            if self.clock() >= entry[0]:
                del self._entries[key]
                return default
            self._entries.move_to_end(key)
            return entry[1]

    def __setitem__(self, key, value):
        with self._lock:
            self._entries[key] = (self.clock() + self.ttl, value)
            self._entries.move_to_end(key)
            while len(self._entries) > self.maxsize:
                self._entries.popitem(last=False)

    def clear(self):
        with self._lock:
            self._entries.clear()

    def __len__(self):
        with self._lock:
            return len(self._entries)
