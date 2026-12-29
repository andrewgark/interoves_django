"""ru.interoves.com reachability, probed from AWS by the integrations worker."""
import json
from datetime import datetime, timedelta, timezone as dt_timezone
from unittest.mock import patch

from django.core.cache import cache, caches
from django.test import Client, SimpleTestCase, override_settings
from django.utils import timezone

from games.ops.health import ru_proxy
from games.ops.health.ru_proxy import (
    STATE_KEY,
    VPS_BEAT_KEY,
    VPS_USER_AGENT,
    ProbeResult,
    record_vps_beat,
    run_ru_proxy_health_check,
)
from games.ops.workers.contract import WORKER_REGISTRY

T0 = datetime(2026, 12, 3, 19, 5, tzinfo=dt_timezone.utc)
OK = ProbeResult(True, 'http 200', 0.3)
STALL = ProbeResult(False, 'http 504', 5.0)
DARK = ProbeResult(False, 'timeout', 15.0)


LOCMEM_CACHES = {
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'ru-proxy-default'},
    'shared': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'ru-proxy-shared'},
}


@override_settings(CACHES=LOCMEM_CACHES)
class RuProxyHealthTests(SimpleTestCase):
    def setUp(self):
        cache.delete(STATE_KEY)
        caches['shared'].delete(VPS_BEAT_KEY)
        sender = patch.object(ru_proxy, '_send', return_value=True)
        self.send = sender.start()
        self.addCleanup(sender.stop)

    def run_at(self, minute, result):
        return run_ru_proxy_health_check(
            now=T0 + timedelta(minutes=minute), probe_fn=lambda url: result, ip_fn=lambda: '18.199.101.175',
        )

    def test_healthy_sends_nothing(self):
        for minute in range(3):
            self.assertTrue(self.run_at(minute, OK)['ok'])
        self.send.assert_not_called()

    def test_one_failed_probe_is_not_an_outage(self):
        self.run_at(0, STALL)
        self.run_at(1, OK)
        self.send.assert_not_called()

    def test_outage_alerts_once_and_reports_recovery(self):
        self.run_at(0, STALL)
        self.run_at(1, STALL)
        self.run_at(2, STALL)
        self.assertEqual(self.send.call_count, 1)
        alert = self.send.call_args.args[0]
        self.assertIn('2 проверки подряд', alert)
        self.assertIn('Tailscale', alert)

        self.run_at(4, OK)
        self.assertEqual(self.send.call_count, 2)
        recovery = self.send.call_args.args[0]
        self.assertIn('~4 мин', recovery)
        self.assertIn('19:05 UTC', recovery)
        self.assertEqual(cache.get(STATE_KEY), {'fails': 0})

    def test_dark_vps_names_ultravds(self):
        self.run_at(0, DARK)
        self.run_at(1, DARK)
        self.assertIn('UltraVDS не отвечает', self.send.call_args.args[0])

    def test_dark_probe_with_fresh_vps_beat_blames_the_path(self):
        record_vps_beat(T0 + timedelta(seconds=30))
        self.run_at(0, DARK)
        self.run_at(1, DARK)
        alert = self.send.call_args.args[0]
        self.assertIn('UltraVDS жив: 30 с назад', alert)
        self.assertIn('18.199.101.175', alert)
        self.assertNotIn('баланс', alert)

    def test_flapping_path_alerts_once_and_recovers_after_a_steady_run(self):
        # 2026-12-29: a third of the probes got through from a blocked IP.
        def run(minute, result):
            record_vps_beat(T0 + timedelta(minutes=minute))
            self.run_at(minute, result)

        for minute in range(30):
            run(minute, OK if minute % 3 == 2 else DARK)
        self.assertEqual(self.send.call_count, 1)
        run(30, DARK)
        for minute in range(31, 40):
            run(minute, OK)
        self.assertEqual(self.send.call_count, 1)
        run(40, OK)
        self.assertEqual(self.send.call_count, 2)
        self.assertIn('~31 мин, с 19:05 UTC', self.send.call_args.args[0])
        self.assertEqual(cache.get(STATE_KEY), {'fails': 0})

    def test_proxy_failure_during_a_blocked_path_is_alerted(self):
        record_vps_beat(T0)
        self.run_at(0, DARK)
        self.run_at(1, DARK)
        self.assertEqual(self.send.call_count, 1)
        # The VPS falls silent: its last beat goes stale.
        self.run_at(5, DARK)
        self.assertEqual(self.send.call_count, 1)
        self.send.return_value = False
        self.run_at(6, DARK)
        self.send.return_value = True
        self.run_at(7, DARK)
        self.run_at(8, DARK)
        self.assertEqual(self.send.call_count, 3)
        self.assertIn('UltraVDS не отвечает', self.send.call_args.args[0])
        # A real outage ends with the first good probe.
        self.run_at(9, OK)
        self.assertEqual(self.send.call_count, 4)
        self.assertIn('~4 мин, с 19:10 UTC', self.send.call_args.args[0])

    def test_stale_vps_beat_still_names_ultravds(self):
        record_vps_beat(T0 - timedelta(minutes=5))
        self.run_at(0, DARK)
        self.run_at(1, DARK)
        self.assertIn('UltraVDS не отвечает', self.send.call_args.args[0])

    def test_vps_beat_does_not_change_a_tailscale_stall(self):
        record_vps_beat(T0)
        self.run_at(0, STALL)
        self.run_at(1, STALL)
        self.assertIn('Tailscale', self.send.call_args.args[0])

    def test_failed_delivery_is_retried_next_minute(self):
        self.send.return_value = False
        self.run_at(0, STALL)
        self.run_at(1, STALL)
        self.send.return_value = True
        self.run_at(2, STALL)
        self.assertEqual(self.send.call_count, 2)
        self.run_at(3, OK)
        self.assertEqual(self.send.call_count, 3)

    def test_probe_classifies_http_errors(self):
        import urllib.error

        error = urllib.error.HTTPError('https://ru.interoves.com/health/live/', 502, 'Bad Gateway', {}, None)
        with patch('urllib.request.urlopen', side_effect=error):
            self.assertEqual(ru_proxy.probe('https://ru.interoves.com/health/live/').detail, 'http 502')
        with patch('urllib.request.urlopen', side_effect=urllib.error.URLError(TimeoutError())):
            self.assertEqual(ru_proxy.probe('https://ru.interoves.com/health/live/').detail, 'timeout')
        with patch('urllib.request.urlopen', side_effect=urllib.error.URLError(ConnectionRefusedError())):
            self.assertTrue(ru_proxy.probe('https://ru.interoves.com/health/live/').detail.startswith('connect:'))


@override_settings(ROOT_URLCONF='interoves_django.urls', CACHES=LOCMEM_CACHES)
class VpsBeatViewTests(SimpleTestCase):
    def setUp(self):
        caches['shared'].delete(VPS_BEAT_KEY)

    def test_vps_tunnel_check_records_a_beat(self):
        response = Client().get('/health/live/', HTTP_USER_AGENT=VPS_USER_AGENT)
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(caches['shared'].get(VPS_BEAT_KEY))

    def test_other_liveness_checks_leave_no_beat(self):
        Client().get('/health/live/', HTTP_USER_AGENT='ELB-HealthChecker/2.0')
        Client().get('/health/live/', HTTP_USER_AGENT=ru_proxy.USER_AGENT)
        self.assertIsNone(caches['shared'].get(VPS_BEAT_KEY))

    def test_cache_failure_keeps_liveness_ok(self):
        with patch.object(caches['shared'], 'set', side_effect=ConnectionError('redis down')):
            response = Client().get('/health/live/', HTTP_USER_AGENT=VPS_USER_AGENT)
        self.assertEqual(response.status_code, 200)


@override_settings(ROOT_URLCONF='interoves_django.urls')
class RuProxyHealthWorkerTests(SimpleTestCase):
    def post(self, scheduled_for):
        body = json.dumps({
            'version': 1,
            'type': 'ru_proxy.health_check',
            'run_id': 'run-1',
            'scheduled_for': scheduled_for.isoformat(),
            'dedupe_key': 'ru_proxy.health_check:minute',
            'payload': {},
        }).encode()
        with patch.dict('os.environ', {'INTEROVES_RUNTIME_ROLE': 'integration-worker'}, clear=False):
            return Client().post(
                '/internal/worker/integrations/', body, content_type='application/json',
                HTTP_USER_AGENT='aws-sqsd/2.0', HTTP_X_AWS_SQSD_MSGID='message-1',
            )

    def test_in_the_integrations_contract(self):
        self.assertIn('ru_proxy.health_check', WORKER_REGISTRY.get('integrations').message_types)

    def test_worker_runs_the_check(self):
        with patch('games.ops.health.ru_proxy.run_ru_proxy_health_check', return_value={'ok': True}) as check:
            response = self.post(timezone.now())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['status'], 'ok')
        check.assert_called_once()

    def test_late_probe_is_skipped(self):
        with patch('games.ops.health.ru_proxy.run_ru_proxy_health_check') as check:
            response = self.post(timezone.now() - timedelta(minutes=3))
        self.assertEqual(response.json()['status'], 'skipped_stale')
        check.assert_not_called()
