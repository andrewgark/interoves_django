"""games.daily.timing.reports: one alert per failure, not one per player."""
from unittest.mock import patch

from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase

from games.daily.timing import reports

PATH = '/abyss/cryptic/b-1/timing/'
MISSING = {'last_status': 404, 'last_error': 'missing', 'last_action': 'start'}


def anon_request(anon_key, path=PATH):
    request = RequestFactory().post(path, HTTP_USER_AGENT='Mozilla/5.0 (iPhone) Safari/604.1')
    request.user = type('Anon', (), {'is_authenticated': False})()
    request.anon_key_for_test = anon_key
    return request


@patch('games.daily.timing.reports.log_auth_event')
@patch('games.daily.timing.reports.gameplay_anon_key', side_effect=lambda request: request.anon_key_for_test)
@patch('games.ops.telegram.bot.alerts.publish_admin_alert')
class GroupedAlertTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def _report(self, anon_key, *, reason='start_failed', details=MISSING, path=PATH):
        return reports.handle_client_report(
            anon_request(anon_key, path), {'reason': reason, 'details': dict(details)},
        )

    def _texts(self, publish):
        return [call.kwargs['payload']['text'] for call in publish.call_args_list]

    def test_players_with_the_same_failure_get_one_alert_and_counts(self, publish, _anon, _log):
        for number in range(1, 11):
            self.assertEqual(self._report('anon{:04d}'.format(number)), (True, ''))
        texts = self._texts(publish)
        self.assertEqual(len(texts), 3)
        self.assertIn('Таймер решения не идёт', texts[0])
        self.assertIn('Диагностика', texts[0])
        self.assertIn('игроков за час: 3', texts[1])
        self.assertIn('игроков за час: 10', texts[2])
        self.assertIn('404 missing', texts[2])
        self.assertIn(PATH, texts[2])
        self.assertIn('anon0010', texts[2])

    def test_a_different_failure_is_its_own_group(self, publish, _anon, _log):
        self._report('anon0001')
        self._report('anon0002', details={**MISSING, 'last_status': 503, 'last_error': 'temporarily_unavailable'})
        self._report('anon0003', path='/abyss/cryptic/b-2/timing/')
        self._report('anon0004', reason='timer_unavailable')
        self.assertEqual(len(self._texts(publish)), 4)
        self.assertTrue(all('Таймер решения не идёт' in text for text in self._texts(publish)))

    def test_one_player_still_counts_once(self, publish, _anon, _log):
        for _ in range(5):
            self._report('anon0001')
        self.assertEqual(publish.call_count, 1)
        self._report('anon0002')
        self._report('anon0003')
        self.assertIn('игроков за час: 3', self._texts(publish)[-1])

    def test_timer_unavailable_is_a_known_reason(self, publish, _anon, _log):
        self.assertEqual(self._report('anon0001', reason='timer_unavailable'), (True, ''))
        self.assertIn('клиент перестал пробовать', self._texts(publish)[0])
