"""Internal dispatch adapter. No network server is started."""
import base64
import threading
from urllib.parse import urlsplit
from app_paths import RESOURCE_DIR

from infrastructure.protocol import DESKTOP_CONTEXT


class DesktopBridge:
    def __init__(self):
        self._stop = threading.Event()

    def request(self, path, method="GET", body=None):
        if self._stop.is_set():
            raise RuntimeError("应用已关闭")
        parsed = urlsplit(path)
        if parsed.scheme or parsed.netloc or not parsed.path.startswith("/api/") or parsed.fragment:
            raise ValueError("仅允许应用内部操作")
        if method not in ("GET", "POST"):
            raise ValueError("不支持的操作")
        from web.app import app
        with app.test_client() as client:
            response = client.open(path, method=method, data=body,
                                   content_type="application/json",
                                   environ_overrides={"databoard.desktop": DESKTOP_CONTEXT})
            return {"status": response.status_code, "body": response.get_data(as_text=True)}

    def open_link(self, url):
        """Research windows have no privileged Python bridge."""
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError("仅支持 HTTPS 资料链接")
        import webview
        webview.create_window("DataBoard · 资料", url=url, width=1000, height=760)


def render_dashboard():
    from flask import render_template
    from web.app import app
    static = RESOURCE_DIR / "web" / "static"
    with app.test_request_context():
        return render_template(
            "index.html", can_configure_deepseek=True,
            desktop_bridge=(static / "desktop.js").read_text(encoding="utf-8"),
            fundamentals_css=(static / "fundamentals.css").read_text(encoding="utf-8"),
            fundamentals_js=(static / "fundamentals.js").read_text(encoding="utf-8"),
            icon_data=base64.b64encode((static / "databoard.png").read_bytes()).decode("ascii"),
        )
