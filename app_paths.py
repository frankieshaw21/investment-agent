"""Immutable resources and persistent per-user data for desktop installations."""
import os
from pathlib import Path
import shutil
import sys

RESOURCE_DIR = Path(__file__).resolve().parent


def user_data_dir():
    override = os.environ.get("DATABOARD_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "DataBoard"
    return Path.home() / "Library" / "Application Support" / "DataBoard"


DATA_DIR = user_data_dir()


def initialize_data():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    marker = DATA_DIR / ".initialized"
    if not marker.exists():
        if not getattr(sys, "frozen", False) and RESOURCE_DIR != DATA_DIR:
            for name in (".env", "portfolio.json", "watchlist.json", "trades.json", "chat_history.json"):
                source, target = RESOURCE_DIR / name, DATA_DIR / name
                if source.is_file() and not target.exists():
                    shutil.copy2(source, target)
            source = RESOURCE_DIR / "data"
            if source.is_dir():
                for item in source.rglob("*"):
                    target = DATA_DIR / "data" / item.relative_to(source)
                    if item.is_file() and not target.exists():
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(item, target)
        for name in ("portfolio.json", "watchlist.json", "trades.json"):
            target = DATA_DIR / name
            if not target.exists():
                target.write_text("[]\n", encoding="utf-8")
        marker.touch()
    (DATA_DIR / "data").mkdir(exist_ok=True)
    env = DATA_DIR / ".env"
    env.touch(exist_ok=True)
    if os.name == "posix":
        env.chmod(0o600)
    from dotenv import load_dotenv
    load_dotenv(env)
