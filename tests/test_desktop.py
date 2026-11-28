import json
import os
import socket
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

# Never use the user's live portfolio, .env, or knowledge database in tests.
_sandbox = tempfile.TemporaryDirectory()
os.environ['DATABOARD_DATA_DIR'] = _sandbox.name
import app_paths
from desktop_bridge import DesktopBridge, render_dashboard


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.object(app_paths, 'RESOURCE_DIR', Path(_sandbox.name) / 'missing-source'):
            app_paths.initialize_data()
        from web.app import app
        cls.app = app

    def test_http_access_is_rejected_even_with_legacy_token(self):
        with self.app.test_client() as client:
            for path in ('/', '/api/watchlist', '/api/settings/deepseek', '/static/databoard.png'):
                self.assertEqual(client.get(path, headers={'X-Auth-Token': 'test'}).status_code, 403)
            self.assertEqual(client.post('/api/trades/add', json={}).status_code, 403)

    def test_bridge_read_write_and_validation(self):
        bridge = DesktopBridge()
        result = bridge.request('/api/chat-history/save', 'POST', json.dumps({'sessions': [{'id': 'test'}]}))
        self.assertEqual(result['status'], 200)
        result = bridge.request('/api/chat-history')
        self.assertEqual(json.loads(result['body'])['sessions'][0]['id'], 'test')
        self.assertEqual(bridge.request('/api/chat', 'POST', '{}')['status'], 400)
        self.assertEqual(bridge.request('/api/settings/deepseek')['status'], 200)
        for path in ('https://example.com/api/chat', '//example.com/api/chat', '/', '/static/file'):
            with self.assertRaises(ValueError):
                bridge.request(path)
        bridge._stop.set()
        with self.assertRaises(RuntimeError):
            bridge.request('/api/watchlist')

    def test_render_and_dispatch_never_bind_a_socket(self):
        with patch.object(socket.socket, 'bind', side_effect=AssertionError('HTTP listener forbidden')):
            render_dashboard()
            self.assertEqual(DesktopBridge().request('/api/chat-history')['status'], 200)

    def test_platform_data_paths(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch.object(app_paths.sys, 'platform', 'darwin'):
                self.assertEqual(app_paths.user_data_dir(), Path.home() / 'Library' / 'Application Support' / 'DataBoard')
            with patch.object(app_paths.sys, 'platform', 'win32'), patch.dict(os.environ, {'LOCALAPPDATA': '/test/local'}):
                self.assertEqual(app_paths.user_data_dir(), Path('/test/local/DataBoard'))

    def test_dashboard_has_embedded_assets_and_no_http_dependency(self):
        html = render_dashboard()
        self.assertIn('window.pywebview.api.request', html)
        self.assertIn('data:image/png;base64,', html)
        self.assertNotIn('src="/static/', html)
        self.assertNotIn('href="/static/', html)
        self.assertNotIn('dashboardToken', html)

    def test_migration_preserves_existing_and_copies_legacy_files(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source, target = root / 'old', root / 'new'
            source.mkdir()
            target.mkdir()
            (source / 'portfolio.json').write_text('[{"code":"old"}]')
            (source / 'watchlist.json').write_text('[{"code":"watch"}]')
            (target / 'portfolio.json').write_text('[]')
            with patch.object(app_paths, 'RESOURCE_DIR', source), patch.object(app_paths, 'DATA_DIR', target):
                app_paths.initialize_data()
                self.assertEqual((target / 'portfolio.json').read_text(), '[]')
                self.assertEqual((target / 'watchlist.json').read_text(), '[{"code":"watch"}]')
                (source / 'watchlist.json').write_text('[]')
                app_paths.initialize_data()
                self.assertEqual((target / 'watchlist.json').read_text(), '[{"code":"watch"}]')

    def test_external_links_use_unprivileged_window(self):
        with patch('webview.create_window') as create:
            DesktopBridge().open_link('https://example.com/report')
            self.assertNotIn('js_api', create.call_args.kwargs)
        with self.assertRaises(ValueError):
            DesktopBridge().open_link('file:///etc/passwd')


    def test_local_endpoints_and_news_blueprint(self):
        from app_paths import DATA_DIR
        from infrastructure.storage import save_json
        import requests
        for name in ('portfolio.json', 'watchlist.json', 'trades.json'):
            save_json(DATA_DIR / name, [])
        with patch('requests.sessions.Session.request', side_effect=AssertionError('Unexpected network')), \
             patch('web.news._news_pool', return_value=[]):
            paths = ('/api/portfolio', '/api/portfolio/list', '/api/profit-summary',
                     '/api/signals', '/api/watchlist', '/api/trades', '/api/events',
                     '/api/fundamentals', '/api/portfolio/health', '/api/portfolio/attribution',
                     '/api/daily-news', '/api/bank-sector', '/api/settings/deepseek')
            for path in paths:
                with self.subTest(path=path):
                    result = DesktopBridge().request(path)
                    self.assertEqual(result['status'], 200, result['body'])
                    json.loads(result['body'])

    def test_trade_endpoint_lifecycle_and_failed_write_rollback(self):
        from app_paths import DATA_DIR
        from infrastructure.storage import save_json, load_json
        from web import app as controller
        for name in ('portfolio.json', 'trades.json'):
            save_json(DATA_DIR / name, [])
        bridge = DesktopBridge()
        buy = {'code': '000001', 'name': '测试', 'action': 'buy', 'price': 10, 'shares': 100}
        result = bridge.request('/api/trades/add', 'POST', json.dumps(buy))
        self.assertEqual(result['status'], 200, result['body'])
        before = load_json(DATA_DIR / 'trades.json', [])
        sell = dict(buy, action='sell', shares=101)
        self.assertEqual(bridge.request('/api/trades/add', 'POST', json.dumps(sell))['status'], 400)
        self.assertEqual(load_json(DATA_DIR / 'trades.json', []), before)
        original_save = controller._save_json_file
        failed = [False]
        def fail_portfolio_once(path, value):
            if str(path).endswith('portfolio.json') and not failed[0]:
                failed[0] = True
                raise OSError('simulated disk failure')
            original_save(path, value)
        extra = dict(before[0], id='additional_trade', shares=50)
        with patch.object(controller, '_save_json_file', side_effect=fail_portfolio_once):
            with self.assertRaises(OSError): controller._commit_trade_state(before + [extra])
        self.assertEqual(load_json(DATA_DIR / 'trades.json', []), before)
        self.assertEqual(load_json(DATA_DIR / 'portfolio.json', [])[0]['shares'], 100)
        sell['shares'] = 100
        self.assertEqual(bridge.request('/api/trades/add', 'POST', json.dumps(sell))['status'], 200)
        self.assertEqual(load_json(DATA_DIR / 'portfolio.json', []), [])

    def test_profit_curve_with_history(self):
        from tools import portfolio_tracker
        history = [{'date': '2026-01-01', 'profit_pct': 0, 'total_value': 100, 'profit': 0},
                   {'date': '2026-01-02', 'profit_pct': 10, 'total_value': 110, 'profit': 10}]
        with patch.object(portfolio_tracker, '_load_history', return_value=history):
            result = DesktopBridge().request('/api/profit-curve')
        self.assertEqual(result['status'], 200, result['body'])
        self.assertEqual(json.loads(result['body'])['stats']['total_profit'], 10)


if __name__ == '__main__':
    unittest.main()
