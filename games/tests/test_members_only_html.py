from types import SimpleNamespace

from django.test import SimpleTestCase
from django.utils.safestring import SafeData, mark_safe

from games.site.pages.hub.links import inline_rules_kicker, members_only_html

ANON = SimpleNamespace(is_authenticated=False)
USER = SimpleNamespace(is_authenticated=True)
HTML = mark_safe(
    '<p>Join us!<!--members-only--> <a href="https://t.me/+invite">Chat</a><!--/members-only--></p>'
)


class MembersOnlyHtmlTests(SimpleTestCase):
    def test_signed_in_user_keeps_the_block(self):
        html = members_only_html(HTML, USER)
        self.assertIn('https://t.me/+invite', html)
        self.assertNotIn('members-only', html)
        self.assertIsInstance(html, SafeData)

    def test_anonymous_visitor_never_gets_the_invite(self):
        html = members_only_html(HTML, ANON)
        self.assertEqual(html, '<p>Join us!</p>')
        self.assertIsInstance(html, SafeData)

    def test_html_without_markers_and_empty_values_pass_through(self):
        self.assertEqual(members_only_html('<p>x</p>', ANON), '<p>x</p>')
        self.assertIsNone(members_only_html(None, ANON))

    def test_kicker_above_a_heading_becomes_a_cell(self):
        html = members_only_html(
            '<p class="pal-kicker">Стены</p><h2 id="rules-modal-title" class="pal-title">как играть</h2>',
            ANON,
        )
        self.assertNotIn('pal-kicker', html)
        self.assertIn('<span class="new-cell">Стены</span>', html)
        self.assertIn('new-cell-row', html)
        self.assertIn('как играть', html)

    def test_kicker_without_a_heading_becomes_the_title(self):
        html = inline_rules_kicker('<p class="pal-kicker">Палиндромы</p><p class="pal-lead">Текст</p>')
        self.assertEqual(html, '<h2 class="pal-title">Палиндромы</h2><p class="pal-lead">Текст</p>')
        self.assertIsInstance(inline_rules_kicker(mark_safe('<p class="pal-kicker">Бездна</p>')), SafeData)
