"""A «клетка бланка» (.new-cell) always carries a word or an icon.

An empty square in front of a heading or a note read as an unchecked checkbox,
and players tried to tick it. Since 2026-12-29 such places use .new-mark-icon
(docs/design-direction.md, «Словарь»). This guards against copying the old
markup back in.
"""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

ROOT = Path(settings.BASE_DIR)
SCAN = (
    (ROOT / 'static/templates', '*.html'),
    (ROOT / 'static/js', '*.js'),
    (ROOT / 'games', '*.py'),
)
# <span class="new-cell ..." aria-hidden="true"></span> with nothing inside.
EMPTY_CELL_HTML_RE = re.compile(
    r'<(?P<tag>[a-z]+)\b[^>]*\bclass="new-cell(?:\s[^"]*)?"[^>]*>\s*</(?P=tag)>',
)
# player_game_stats.js style: html('span', 'new-cell') without text.
EMPTY_CELL_JS_RE = re.compile(r"""html\(\s*'[a-z]+'\s*,\s*'new-cell(?:\s[^']*)?'\s*\)""")


class EmptyCellTests(SimpleTestCase):
    def test_no_cell_without_content(self):
        found = []
        for base, pattern in SCAN:
            for path in base.rglob(pattern):
                if path.name == 'test_new_ui_cells.py':
                    continue
                text = path.read_text(encoding='utf-8')
                for regex in (EMPTY_CELL_HTML_RE, EMPTY_CELL_JS_RE):
                    for match in regex.finditer(text):
                        line = text.count('\n', 0, match.start()) + 1
                        found.append(f'{path.relative_to(ROOT)}:{line}: {match.group(0)}')
        self.assertEqual(found, [], 'Пустая клетка читается как чекбокс; поставьте .new-mark-icon')

    def test_patterns_catch_the_old_markup(self):
        self.assertRegex('<span class="new-cell new-cell--empty" aria-hidden="true"></span>', EMPTY_CELL_HTML_RE)
        self.assertRegex('<span class="new-cell" aria-hidden="true"></span>', EMPTY_CELL_HTML_RE)
        self.assertNotRegex('<span class="new-cell">Сейчас</span>', EMPTY_CELL_HTML_RE)
        self.assertNotRegex('<span class="new-cell-row__text"></span>', EMPTY_CELL_HTML_RE)
        self.assertRegex("item.appendChild(html('span', 'new-cell'));", EMPTY_CELL_JS_RE)
        self.assertNotRegex("html('b', '', part[1] + '%')", EMPTY_CELL_JS_RE)
