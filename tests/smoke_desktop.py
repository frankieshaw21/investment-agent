"""Optional real WKWebView/WebView2 smoke test, using empty temporary data."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
_sandbox = tempfile.TemporaryDirectory()
os.environ['DATABOARD_DATA_DIR'] = _sandbox.name
import app_paths
with patch.object(app_paths, 'RESOURCE_DIR', Path(_sandbox.name) / 'no-legacy-data'):
    app_paths.initialize_data()

import requests
import webview
from desktop_bridge import DesktopBridge, render_dashboard
from infrastructure.http import market_sessions

errors = []
bridge = DesktopBridge()
html = render_dashboard().replace('<head>', '<head><script>window.__smokeErrors=[];window.addEventListener("error", e => window.__smokeErrors.push(e.message));</script>', 1)
window = webview.create_window('DataBoard 自测（临时空数据）', html=html, js_api=bridge, width=1100, height=760)


def verify():
    try:
        if not window.events.loaded.wait(20):
            raise AssertionError('Native window load timed out')
        window.evaluate_js('fetch("/api/settings/deepseek").then(r => r.json()).then(r => window.__smokeResult=r).catch(e => window.__smokeErrors.push(String(e)))')
        for _ in range(100):
            result = window.evaluate_js('window.__smokeResult || null')
            if result is not None:
                break
            time.sleep(.1)
        else:
            raise AssertionError('Native IPC timed out')
        assert 'configured' in result, result
        for index in (0, 3, 4, 5, 6):
            window.evaluate_js(f'showTab({index})')
        time.sleep(.5)
        js_errors = window.evaluate_js('window.__smokeErrors')
        assert not js_errors, js_errors
        assert webview.http.global_server is None, 'Unexpected HTTP server'
        print(json.dumps({'native_gui': 'PASS', 'ipc': 'PASS', 'tabs': 'PASS', 'javascript_errors': js_errors, 'http_server': False}))
    except Exception as error:
        errors.append(str(error))
    finally:
        bridge._stop.set()
        window.destroy()


with patch('requests.sessions.Session.request', side_effect=requests.Timeout('Offline smoke fixture')):
    webview.start(verify, gui='cocoa' if sys.platform == 'darwin' else 'edgechromium', http_server=False)
market_sessions.close()
if errors:
    raise SystemExit('; '.join(errors))
