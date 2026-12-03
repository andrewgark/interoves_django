from types import SimpleNamespace

from django.test import SimpleTestCase

from games.site.http.tags.filters import results_row_key


class ResultsRowKeyTests(SimpleTestCase):
    def test_key_is_stable_and_distinct_per_actor(self):
        user = SimpleNamespace(user_id=5, anon_key=None)
        self.assertEqual(results_row_key(user), results_row_key(SimpleNamespace(user_id=5)))
        self.assertNotEqual(results_row_key(user), results_row_key(SimpleNamespace(user_id=6)))
        team = SimpleNamespace(is_team_results_row=True, pk=5)
        self.assertNotEqual(results_row_key(team), results_row_key(user))

    def test_anon_key_does_not_reach_the_page(self):
        key = results_row_key(SimpleNamespace(user_id=None, anon_key='secret-browser-key'))
        self.assertTrue(key)
        self.assertNotIn('secret', key)

    def test_unknown_actor_has_no_key(self):
        self.assertEqual(results_row_key(SimpleNamespace()), '')
