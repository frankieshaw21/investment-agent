import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from unittest.mock import Mock, patch

from infrastructure.cache import TTLCache
from infrastructure.http import SessionPool
from infrastructure.storage import load_json, save_json
from domain.ledger import _calculate_trade_state
from tools import quote


class CacheTests(unittest.TestCase):
    def test_expiry_lru_and_capacity(self):
        now = [0]
        cache = TTLCache(2, 10, lambda: now[0])
        cache['a'] = 1; cache['b'] = 2
        self.assertEqual(cache.get('a'), 1)
        cache['c'] = 3
        self.assertIsNone(cache.get('b'))
        now[0] = 10
        self.assertIsNone(cache.get('a'))
        for i in range(10000): cache[i] = i
        self.assertEqual(len(cache), 2)

    def test_quote_cache_and_lock_capacity(self):
        quote._QUOTE_CACHE.clear()
        for i in range(10000): quote._QUOTE_CACHE[str(i)] = (0, [])
        self.assertEqual(len(quote._QUOTE_CACHE), 1024)
        self.assertEqual(len(quote._QUOTE_FETCH_LOCKS), 64)
        quote._QUOTE_CACHE.clear()

    def test_concurrent_kline_requests_share_raw_and_close_cache(self):
        quote._KLINE_CACHE.clear()
        response = Mock()
        response.json.return_value = {'data': {'sz000001': {'day': [[str(i), '1', str(i+1)] for i in range(120)]}}}
        session = Mock()
        def get(*args, **kwargs):
            time.sleep(.02)
            return response
        session.get.side_effect = get
        @contextmanager
        def pooled(): yield session
        with patch.object(quote, '_session', pooled):
            with ThreadPoolExecutor(max_workers=8) as workers:
                values = list(workers.map(lambda _: quote.get_closes('000001', 60), range(8)))
            self.assertEqual(session.get.call_count, 1)
            self.assertTrue(all(value == list(range(61, 121)) for value in values))
            raw = quote.get_klines_raw('000001', 20)
            raw[0][2] = 'changed'
            self.assertNotEqual(quote.get_klines_raw('000001', 20)[0][2], 'changed')
            quote.get_closes('000001', 250)
            self.assertEqual(session.get.call_count, 2)

    def test_kline_failure_has_short_negative_cache(self):
        quote._KLINE_CACHE.clear()
        session = Mock()
        import requests
        session.get.side_effect = requests.Timeout()
        @contextmanager
        def pooled(): yield session
        with patch.object(quote, '_session', pooled):
            self.assertEqual(quote.get_klines_raw('000002'), [])
            self.assertIsNone(quote.get_closes('000002'))
            self.assertEqual(session.get.call_count, 1)


class PersistenceTests(unittest.TestCase):
    def test_cached_values_are_isolated_and_external_edits_visible(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'data.json'
            save_json(path, [{'value': 1}])
            value = load_json(path, [])
            value[0]['value'] = 99
            self.assertEqual(load_json(path, [])[0]['value'], 1)
            path.write_text('[{"value": 1234}]')
            self.assertEqual(load_json(path, [])[0]['value'], 1234)
            path.unlink()
            self.assertEqual(load_json(path, []), [])

    def test_failed_write_preserves_original(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'data.json'
            save_json(path, {'value': 1})
            with self.assertRaises(ValueError): save_json(path, {'value': float('nan')})
            self.assertEqual(load_json(path, {}), {'value': 1})
            self.assertEqual(len(list(Path(directory).iterdir())), 1)


class PoolTests(unittest.TestCase):
    def test_reuse_exception_and_close(self):
        session = Mock()
        factory = Mock(return_value=session)
        pool = SessionPool(size=1, factory=factory)
        with self.assertRaises(ValueError):
            with pool.session() as acquired:
                self.assertIs(acquired, session)
                raise ValueError('consumer failed')
        with pool.session() as acquired: self.assertIs(acquired, session)
        self.assertEqual(factory.call_count, 1)
        pool.close()
        session.close.assert_called_once()
        with self.assertRaises(RuntimeError):
            with pool.session(): pass

    def test_concurrent_borrowers_never_share_sessions(self):
        pool = SessionPool(2, factory=Mock)
        in_use = set()
        lock = threading.Lock()
        peak = [0]
        def task(_):
            with pool.session() as session:
                with lock:
                    self.assertNotIn(id(session), in_use)
                    in_use.add(id(session)); peak[0] = max(peak[0], len(in_use))
                time.sleep(.01)
                with lock: in_use.remove(id(session))
        with ThreadPoolExecutor(max_workers=8) as workers: list(workers.map(task, range(16)))
        self.assertEqual(peak[0], 2)
        pool.close()


class LedgerTests(unittest.TestCase):
    def trade(self, action, shares, price, day):
        return dict(code='000001', action=action, shares=shares, price=price, date=day)

    def test_cost_profit_order_and_metadata_preserved(self):
        trades = [self.trade('sell', 50, 15, '2026-01-03'), self.trade('buy', 100, 10, '2026-01-01'), self.trade('buy', 100, 12, '2026-01-02')]
        before = json.dumps(trades)
        normalized, portfolio = _calculate_trade_state(trades, [{'code': '000001', 'notes': 'keep', 'stop_loss': 8}])
        self.assertEqual(portfolio[0]['cost'], 11)
        self.assertEqual(portfolio[0]['shares'], 150)
        self.assertEqual(portfolio[0]['notes'], 'keep')
        self.assertEqual(normalized[-1]['profit'], 200)
        self.assertEqual(json.dumps(trades), before)

    def test_oversell_and_invalid_numbers_rejected(self):
        for quantity in (1.5, 0, float('nan'), float('inf')):
            with self.assertRaises(ValueError): _calculate_trade_state([self.trade('buy', quantity, 10, '2026-01-01')])
        with self.assertRaises(ValueError): _calculate_trade_state([self.trade('sell', 100, 10, '2026-01-01')])

    def test_full_sell_leaves_no_position(self):
        _, positions = _calculate_trade_state([self.trade('buy', 100, 10, '2026-01-01'), self.trade('sell', 100, 9, '2026-01-02')])
        self.assertEqual(positions, [])


class DependencyTests(unittest.TestCase):
    def test_startup_does_not_load_ai_or_vector_database(self):
        code = 'import web.app, scheduler, sys; assert not any(n in sys.modules for n in ("langchain_openai", "langgraph", "chromadb", "langchain_core"))'
        subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[1], check=True)

    def test_lazy_registry_preserves_public_tool_exports(self):
        import tools
        self.assertEqual(len(tools.ALL_TOOLS), 25)
        self.assertIs(tools.get_stock_realtime, tools.ALL_TOOLS[0])

    def test_knowledge_initializes_once_under_concurrency(self):
        from knowledge import rag
        client = Mock()
        module = Mock()
        module.PersistentClient.return_value = client
        with patch.object(rag, '_collection', None), patch.dict(sys.modules, {'chromadb': module}):
            with ThreadPoolExecutor(max_workers=8) as workers:
                values = list(workers.map(lambda _: rag.get_collection(), range(16)))
            module.PersistentClient.assert_called_once()
            self.assertTrue(all(value is values[0] for value in values))


class MonitorTests(unittest.TestCase):
    def test_sleep_until_next_slot_skips_weekend(self):
        from datetime import datetime
        from services.monitor import next_check_delay
        from tools.trading_calendar import MARKET_TZ
        friday = datetime(2026, 11, 27, 15, 1, tzinfo=MARKET_TZ)
        monday = datetime(2026, 11, 30, 9, 30, tzinfo=MARKET_TZ)
        self.assertEqual(next_check_delay(friday), (monday - friday).total_seconds())
        morning = datetime(2026, 11, 30, 9, 30, tzinfo=MARKET_TZ)
        self.assertEqual(next_check_delay(morning), 1800)

    def test_monitor_exits_without_work_when_already_stopped(self):
        from services.monitor import start_signal_monitor
        stop = threading.Event(); stop.set()
        thread = start_signal_monitor(stop)
        thread.join(timeout=1)
        self.assertFalse(thread.is_alive())

    def test_signal_transition_deduplicates_and_preserves_missing_quotes(self):
        from services.monitor import _signal_changes
        signal = dict(market='sz', code='000001', name='测试', action='sell', level='warning', signal='warning')
        previous, changes = _signal_changes([signal], {})
        self.assertEqual(len(changes), 1)
        self.assertEqual(_signal_changes([signal], previous)[1], [])
        current, changes = _signal_changes([dict(signal, action='quote_missing')], previous)
        self.assertEqual(current, previous)
        self.assertEqual(changes, [])

    def test_desktop_scheduler_does_not_duplicate_risk_monitor(self):
        import scheduler
        import contextlib
        import io
        instance = Mock()
        with patch('apscheduler.schedulers.background.BackgroundScheduler', return_value=instance), \
             patch.object(scheduler, 'initialize_data'), contextlib.redirect_stdout(io.StringIO()):
            result = scheduler.start_scheduler(background=True, include_risk=False)
        self.assertIs(result, instance)
        self.assertEqual(instance.add_job.call_count, 3)
        self.assertEqual({call.kwargs['id'] for call in instance.add_job.call_args_list},
                         {'daily_report', 'morning_overview', 'portfolio_snapshot'})
        instance.start.assert_called_once()
