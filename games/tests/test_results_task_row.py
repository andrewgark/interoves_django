from django.test import SimpleTestCase

from games.site.http.tags.filters import has_multi_task_group


class ResultsTaskRowTests(SimpleTestCase):
    def test_one_task_per_group_hides_task_row(self):
        self.assertFalse(has_multi_task_group({1: ['a'], 2: ['b']}))
        self.assertFalse(has_multi_task_group({}))
        self.assertFalse(has_multi_task_group(None))

    def test_group_with_several_tasks_shows_task_row(self):
        self.assertTrue(has_multi_task_group({1: ['a'], 2: ['b', 'c']}))
