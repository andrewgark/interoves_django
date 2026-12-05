from django.template import Context, Template
from django.test import SimpleTestCase

from games.site.author_html import drop_stray_end_tags, prepare_author_html, scope_css, wrap_tables


class WrapTablesTests(SimpleTestCase):
    def test_outermost_table_only(self):
        html = 'a<table class="x"><tr><td><TABLE><tr><td>1</td></tr></TABLE></td></tr></table>b'
        self.assertEqual(
            wrap_tables(html),
            'a<div class="new-author-table"><table class="x"><tr><td>'
            '<TABLE><tr><td>1</td></tr></TABLE></td></tr></table></div>b',
        )

    def test_two_tables_and_unclosed(self):
        out = wrap_tables('<table></table><p>x</p><table><tr>')
        self.assertEqual(
            out,
            '<div class="new-author-table"><table></table></div><p>x</p>'
            '<div class="new-author-table"><table><tr></div>',
        )

    def test_table_word_in_style_is_not_a_tag(self):
        html = '<style>/* <table> */ td{}</style><p>x</p>'
        self.assertEqual(wrap_tables(html), html)

    def test_stray_closing_tag_left_alone(self):
        self.assertEqual(wrap_tables('x</table>y'), 'x</table>y')


class DropStrayEndTagsTests(SimpleTestCase):
    def test_stray_main_after_closed_main_dropped(self):
        # Advent day 6: the text ended with </main></main>; the second one
        # closed the page's <main> and pushed the answer form out of the card.
        html = '<title>Rainbow</title><main><p>x</p></main>\n</main>'
        self.assertEqual(drop_stray_end_tags(html), '<title>Rainbow</title><main><p>x</p></main>\n')

    def test_stray_div_dropped_balanced_kept(self):
        html = '<div class="a"><b>1</b></div></div><span>2</span></section>'
        self.assertEqual(drop_stray_end_tags(html), '<div class="a"><b>1</b></div><span>2</span>')

    def test_closing_outer_element_closes_inner_ones(self):
        html = '<div><span>x</div></span>'
        self.assertEqual(drop_stray_end_tags(html), '<div><span>x</div>')

    def test_void_and_self_closing_not_opened(self):
        html = '<img src="a>b.png"><br/><svg><path d="M0"/></svg></img>'
        self.assertEqual(drop_stray_end_tags(html), '<img src="a>b.png"><br/><svg><path d="M0"/></svg>')

    def test_br_and_p_strays_kept(self):
        self.assertEqual(drop_stray_end_tags('a</br>b</p>'), 'a</br>b</p>')

    def test_tags_in_style_script_comment_ignored(self):
        html = '<style>/* </div> */</style><script>if(a</div>)</script><!-- </div> -->x</div>'
        self.assertEqual(
            drop_stray_end_tags(html),
            '<style>/* </div> */</style><script>if(a</div>)</script><!-- </div> -->x',
        )

    def test_prepare_drops_stray_tags_in_plain_html(self):
        self.assertEqual(prepare_author_html('<p>Hi</p></div>'), '<p>Hi</p>')


class ScopeCssTests(SimpleTestCase):
    P = ':where(.s) '

    def test_plain_rules_get_prefix(self):
        self.assertEqual(
            scope_css('td { padding: 8px } th, td:nth-child(2) {x:y}', self.P),
            ':where(.s) td{ padding: 8px } :where(.s) th, :where(.s) td:nth-child(2){x:y}',
        )

    def test_page_selectors_stay_global(self):
        out = scope_css('body{a:b} .new-ui-dark .msw__cell{c:d} :root{e:f}', self.P)
        self.assertEqual(out, 'body{a:b} .new-ui-dark .msw__cell{c:d} :root{e:f}')

    def test_media_inner_rules_scoped_keyframes_untouched(self):
        css = '@import url("https://fonts.googleapis.com/css?family=A");' \
              '@media (max-width: 600px){ .tg td{a:b} }' \
              '@keyframes blink{ from{opacity:0} to{opacity:1} }'
        out = scope_css(css, self.P)
        self.assertIn('@import url("https://fonts.googleapis.com/css?family=A");', out)
        self.assertIn('@media (max-width: 600px){ :where(.s) .tg td{a:b}}', out)
        self.assertIn('@keyframes blink{ from{opacity:0} to{opacity:1} }', out)

    def test_selector_list_comma_inside_is(self):
        self.assertEqual(scope_css(':is(td, th) b{x:y}', self.P), ':where(.s) :is(td, th) b{x:y}')


class PrepareAuthorHtmlTests(SimpleTestCase):
    def test_plain_html_untouched(self):
        self.assertEqual(prepare_author_html('<p>Hi</p>'), '<p>Hi</p>')
        self.assertIsNone(prepare_author_html(None))

    def test_style_wrapped_in_scope_div(self):
        out = prepare_author_html('<table style="margin: 20px auto"><tr><td>A</td></tr></table>'
                                  '<style>td { border: 1px solid #ccc; }</style>')
        self.assertTrue(out.startswith('<div class="ah-'))
        scope = out[len('<div class="'):out.index('"', len('<div class="'))]
        self.assertIn('<style>:where(.%s) td{ border: 1px solid #ccc; }</style>' % scope, out)
        self.assertIn('<div class="new-author-table"><table style="margin: 20px auto">', out)

    def test_answer_popup_keeps_plain_comment_html(self):
        from games.site.pages.play.answers import _answer_popup_html

        out = _answer_popup_html('ОТВЕТ', '<b>bold</b><table><tr><td>1</td></tr></table>')
        self.assertIn('<b>bold</b><div class="new-author-table"><table>', out)
        self.assertIn('<i>x</i>', _answer_popup_html('A', '<i>x</i>'))

    def test_filter_marks_safe(self):
        tpl = Template('{% load author_html %}{{ v|author_html }}|{% filter author_html %}<table></table>{% endfilter %}')
        out = tpl.render(Context({'v': '<table></table>'}))
        self.assertEqual(
            out,
            '<div class="new-author-table"><table></table></div>|'
            '<div class="new-author-table"><table></table></div>',
        )
