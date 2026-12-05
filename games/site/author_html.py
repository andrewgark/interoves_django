"""Author HTML (task and block text, hints, answer comments) made safe for the page.

Authors paste tables and ``<style>`` blocks into these fields. Two things go
wrong on the site:

* a table wider than a phone pushes the whole card sideways;
* a style such as ``td { padding: 8px 24px }`` restyles every cell on the page
  (results, raddle tables), not only the author's own table.

* a closing tag with no opening one in the fragment (``</main>``, ``</div>``)
  closes the page's own element around it, and the answer form after the text
  falls out of the card.

``prepare_author_html`` drops such stray closing tags and fixes the other two
without touching what the author wrote:
each outermost table gets a scrolling wrapper (``.new-author-table`` in
new.css), and the fragment's own selectors are confined to it. The confinement
is a ``:where(.ah-<hash>)`` prefix on a wrapper div: it adds no specificity
(the author's rules weigh what they weighed before) and every browser we
support understands it. A selector that starts from the page itself (``html``,
``body``, ``:root``, the dark-theme class) keeps reaching the page: it was
written for that.
"""
import hashlib
import re

from django.utils.safestring import mark_safe

TABLE_WRAP_OPEN = '<div class="new-author-table">'
TABLE_WRAP_CLOSE = '</div>'

_TABLE_TAG_RE = re.compile(r'<(/?)table\b[^>]*>', re.I)
_STYLE_RE = re.compile(r'<style\b[^>]*>(.*?)</style\s*>', re.I | re.S)
_RAW_TEXT_RE = re.compile(r'<(style|script)\b[^>]*>.*?</\1\s*>', re.I | re.S)
_COMMENT_RE = re.compile(r'/\*.*?\*/', re.S)

# Text whose content is not markup: HTML comments and the raw/RCDATA elements.
_NON_MARKUP_RE = re.compile(
    r'<!--.*?(?:-->|$)|<(style|script|textarea|title|xmp)\b[^>]*>.*?(?:</\1\s*>|$)',
    re.I | re.S,
)
# A start or end tag; quoted attribute values may contain ``>``.
_TAG_RE = re.compile(r'<(/?)([a-zA-Z][^\s/>]*)((?:"[^"]*"|\'[^\']*\'|[^\'">])*)>')
_VOID_TAGS = frozenset(
    'area base br col embed hr img input link meta param source track wbr'.split()
)
# Browsers turn a stray ``</br>`` into ``<br>`` and ``</p>`` into an empty
# paragraph; neither closes a page element, so they keep what the author meant.
_KEEP_STRAY_END_TAGS = frozenset(('br', 'p'))

# Selectors whose first compound names the page, not the fragment.
_PAGE_SELECTOR_RE = re.compile(r'^(html|body|:root)(?![\w-])', re.I)
_PAGE_CLASS_RE = re.compile(r'\.new-ui-dark(?![\w-])')

# At-rules whose block holds style rules, which then get scoped too.
_GROUPING_AT_RULES = ('media', 'supports', 'container', 'layer')


def prepare_author_html(html):
    """Return author HTML with scrolling tables and confined styles (safe string)."""
    if not html:
        return html
    text = str(html)
    if '</' in text:
        text = drop_stray_end_tags(text)
    lowered = text.lower()
    if '<table' in lowered or '<style' in lowered:
        text = scope_styles(wrap_tables(text))
    return mark_safe(text)


def drop_stray_end_tags(html):
    """Remove closing tags that close nothing opened inside the fragment.

    The page parses author HTML in place, so ``</main>`` with no ``<main>``
    before it closes the page's ``<main>`` and everything after the fragment
    (the answer form, hints) lands outside the card. A closing tag that
    matches an element open further out closes the ones inside it too, as a
    browser would. Comments and the text of ``<style>``, ``<script>`` and the
    like are not markup and are left alone.
    """
    skip = [m.span() for m in _NON_MARKUP_RE.finditer(html)]
    out = []
    last = 0
    stack = []
    for m in _TAG_RE.finditer(html):
        if any(start <= m.start() < end for start, end in skip):
            continue
        closing, name = m.group(1), m.group(2).lower()
        if not closing:
            if name not in _VOID_TAGS and not m.group(3).rstrip().endswith('/'):
                stack.append(name)
            continue
        if name in stack:
            del stack[len(stack) - 1 - stack[::-1].index(name):]
        elif name not in _KEEP_STRAY_END_TAGS:
            out.append(html[last:m.start()])
            last = m.end()
    out.append(html[last:])
    return ''.join(out)


def wrap_tables(html):
    """Wrap each outermost ``<table>…</table>`` in ``.new-author-table``.

    Nested tables stay as they are. Tables inside ``<style>`` or ``<script>``
    text are not tags and are skipped. An unclosed table is closed off at the
    end of the fragment so the wrapper never leaks past it.
    """
    raw_spans = [m.span() for m in _RAW_TEXT_RE.finditer(html)]

    def in_raw_text(pos):
        return any(start <= pos < end for start, end in raw_spans)

    out = []
    last = 0
    depth = 0
    for m in _TABLE_TAG_RE.finditer(html):
        if in_raw_text(m.start()):
            continue
        closing = bool(m.group(1))
        if not closing:
            if depth == 0:
                out.append(html[last:m.start()])
                out.append(TABLE_WRAP_OPEN)
                last = m.start()
            depth += 1
        elif depth > 0:
            depth -= 1
            if depth == 0:
                out.append(html[last:m.end()])
                out.append(TABLE_WRAP_CLOSE)
                last = m.end()
    out.append(html[last:])
    if depth > 0:
        out.append(TABLE_WRAP_CLOSE)
    return ''.join(out)


def scope_styles(html):
    """Confine the fragment's ``<style>`` rules to a wrapper div around it."""
    blocks = list(_STYLE_RE.finditer(html))
    if not blocks:
        return html
    scope_class = 'ah-' + hashlib.sha1(html.encode('utf-8')).hexdigest()[:10]
    prefix = ':where(.%s) ' % scope_class

    def rewrite(m):
        css = scope_css(m.group(1), prefix)
        open_tag = m.group(0)[: m.start(1) - m.start(0)]
        return '%s%s</style>' % (open_tag, css)

    body = _STYLE_RE.sub(rewrite, html)
    return '<div class="%s">%s</div>' % (scope_class, body)


def scope_css(css, prefix):
    """Prefix every style-rule selector in ``css`` with ``prefix``."""
    css = _COMMENT_RE.sub('', css)
    out = []
    for prelude, block in _split_css(css):
        if block is None:
            out.append(prelude)  # @import, @charset, stray text
            continue
        head = prelude.strip()
        if head.startswith('@'):
            name = re.match(r'@([\w-]+)', head)
            if name and name.group(1).lower() in _GROUPING_AT_RULES:
                out.append('%s{%s}' % (prelude, scope_css(block, prefix)))
            else:
                out.append('%s{%s}' % (prelude, block))  # @keyframes, @font-face
            continue
        lead = prelude[: len(prelude) - len(prelude.lstrip())]
        out.append('%s%s{%s}' % (lead, _scope_selector_list(head, prefix), block))
    return ''.join(out)


def _scope_selector_list(selectors, prefix):
    parts = []
    for selector in _split_top_level(selectors, ','):
        s = selector.strip()
        if not s:
            continue
        if _PAGE_SELECTOR_RE.match(s) or _PAGE_CLASS_RE.search(s):
            parts.append(s)
        else:
            parts.append(prefix + s)
    return ', '.join(parts)


def _split_css(css):
    """Top-level CSS items: ``(prelude, block)`` or ``(statement, None)``."""
    items = []
    i = 0
    n = len(css)
    start = 0
    quote = None
    while i < n:
        ch = css[i]
        if quote:
            if ch == '\\':
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in '"\'':
            quote = ch
        elif ch == ';':
            items.append((css[start:i + 1], None))
            start = i + 1
        elif ch == '{':
            end = _matching_brace(css, i)
            items.append((css[start:i], css[i + 1:end]))
            i = end + 1
            start = i
            continue
        i += 1
    tail = css[start:]
    if tail.strip():
        items.append((tail, None))
    return items


def _matching_brace(css, open_pos):
    depth = 0
    quote = None
    i = open_pos
    while i < len(css):
        ch = css[i]
        if quote:
            if ch == '\\':
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in '"\'':
            quote = ch
        elif ch == '{':
            depth += 1
        elif ch == '}':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(css)


def _split_top_level(text, sep):
    parts = []
    depth = 0
    start = 0
    for i, ch in enumerate(text):
        if ch in '([':
            depth += 1
        elif ch in ')]':
            depth -= 1
        elif ch == sep and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts
