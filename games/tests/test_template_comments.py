"""A Django ``{# … #}`` comment must close on its own line, or the page prints it.

A comment over several lines needs ``{% comment %}`` … ``{% endcomment %}``.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

_UNCLOSED = re.compile(r'\{#(?!.*?#\})')


class TemplateCommentTests(SimpleTestCase):
    def test_every_short_comment_closes_on_its_line(self):
        root = Path(settings.BASE_DIR)
        broken = []
        for folder in ('static/templates', 'games'):
            for path in (root / folder).rglob('*.html'):
                for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                    if _UNCLOSED.search(line):
                        broken.append('{}:{}'.format(path.relative_to(root), number))
        self.assertEqual(broken, [])
