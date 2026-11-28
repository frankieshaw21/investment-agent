"""Shared atomic JSON persistence. Cache invalidates on file replacement/change."""
from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
from threading import RLock
from infrastructure.cache import TTLCache

WRITE_LOCK = RLock()
_cache = TTLCache(maxsize=32, ttl=60)


def load_json(path, default):
    path = Path(path)
    with WRITE_LOCK:
        try:
            stat = path.stat()
            version = (stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, stat.st_ino)
            cached = _cache.get(str(path))
            if cached is not None and cached[0] == version:
                return deepcopy(cached[1])
            with path.open(encoding='utf-8') as stream:
                value = json.load(stream)
            _cache[str(path)] = (version, value)
            return deepcopy(value)
        except (OSError, ValueError, TypeError):
            return deepcopy(default)


def save_json(path, data):
    path = Path(path)
    with WRITE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix='.tmp-', dir=path.parent, text=True)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            os.replace(temporary, path)
            _cache.clear()
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
