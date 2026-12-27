"""Fetch Russian Wikipedia articles as Censorly plaintext."""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import requests
from django.core.cache import caches

from games.puzzles.censorly.text.tokenize import (
    BLOCK_ATTR_SEP,
    CODE_END,
    CODE_START,
    DETAILS_END,
    DETAILS_START,
    DETAILS_SUMMARY_END,
    DISPLAY_END,
    DISPLAY_START,
    FORMULA_END,
    FORMULA_START,
    QUOTE_END,
    QUOTE_START,
    TABLE_CAPTION,
    TABLE_CELL,
    TABLE_END,
    TABLE_HEADER_CELL,
    TABLE_ROW,
    TABLE_START,
    fold_displayed_compat,
)

logger = logging.getLogger('application')

WIKI_API = 'https://ru.wikipedia.org/w/api.php'
USER_AGENT = 'InterovesCensorly/1.0 (https://interoves.com; game puzzle generator)'
MIN_BODY_CHARS = 400
# Cap for playable payloads; full Москва extract is ~100k chars / huge DOM.
MAX_BODY_CHARS = 28_000

# Trailing wiki sections that add noise for guessing (notes, links, nav).
_TAIL_SECTION_NAMES = (
    'примечания',
    'литература',
    'ссылки',
    'внешние ссылки',
    'см. также',
    'см также',
    'источники',
    'примечания и ссылки',
    'литература и ссылки',
    'галерея',
    'навигация',
    'категории',
)

_SECTION_HEADING_RE = re.compile(
    r'^(={2,})\s*(.+?)\s*\1\s*$',
    re.MULTILINE,
)
_SECTION_HEADING_PREFIX_RE = re.compile(
    r'^(={2,})\s*(.+?)\s*\1(?=\s|$)',
    re.MULTILINE,
)

class WikiFetchError(Exception):
    """Failed to load or validate a Wikipedia article."""


class CensorlyArticleRejected(WikiFetchError):
    """Wikipedia returned an article that cannot be used as a puzzle."""


class WikipediaRequestFailed(WikiFetchError):
    """Wikipedia could not provide a usable API response temporarily."""


class _MathNode:
    __slots__ = ('tag', 'attrs', 'children')

    def __init__(self, tag: str, attrs: dict) -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: list[_MathNode | str] = []


_MATHML_TEX_ESCAPES = {
    '∗': '*', '{': r'\{', '}': r'\}', '%': r'\%', '#': r'\#', '&': r'\&', '_': r'\_', '\\': r'\backslash ',
}
# <mover>/<munder> marks that TeX writes as an accent over the base.
_MATHML_OVER_ACCENTS = {
    '¯': 'overline', '‾': 'overline', '―': 'overline', '_': 'overline',
    '→': 'vec', '⃗': 'vec', '^': 'hat', 'ˆ': 'hat', '~': 'tilde', '˜': 'tilde',
    '˙': 'dot', '¨': 'ddot', '⏞': 'overbrace',
    # Combining marks that MathML also uses as accents.
    '\u0302': 'hat', '\u0303': 'tilde', '\u0304': 'overline', '\u0305': 'overline',
    '\u0307': 'dot', '\u0308': 'ddot',
}
_MATHML_UNDER_ACCENTS = {'_': 'underline', '¯': 'underline', '‾': 'underline', '⏟': 'underbrace'}
_MATHML_SKIPPED = {'annotation', 'annotation-xml', 'mphantom', 'none', 'mprescripts'}
# Unicode that MathML writes for a TeX command whose cleaner rendering differs
# from the bare character (spacing, a normalized glyph, a variant letter).
_MATHML_TEX_COMMANDS = {
    '⋅': 'cdot', '⋯': 'cdots', '…': 'ldots',
    '∑': 'sum', '∏': 'prod', '∫': 'int', '∬': 'iint', '∭': 'iiint', '∮': 'oint', '⩽': 'leqslant', '⩾': 'geqslant',
    'ϕ': 'phi', 'φ': 'varphi', 'ϵ': 'epsilon', 'ε': 'varepsilon',
}
_MATHML_VARIANT_COMMANDS = {
    'double-struck': 'mathbb', 'script': 'mathcal', 'bold-script': 'mathcal',
    'fraktur': 'mathfrak', 'bold-fraktur': 'mathfrak',
}
_MATHML_NAMED_SPACES = {
    'veryverythinmathspace': 1 / 18, 'verythinmathspace': 2 / 18, 'thinmathspace': 3 / 18,
    'mediummathspace': 4 / 18, 'thickmathspace': 5 / 18, 'verythickmathspace': 6 / 18,
    'veryverythickmathspace': 7 / 18,
}


def _mathml_text(node: _MathNode) -> str:
    return ''.join(
        child if isinstance(child, str) else _mathml_text(child) for child in node.children
    ).strip()


def _mathml_unwrap(node: _MathNode) -> _MathNode:
    """The single element inside grouping rows such as MathJax's OPEN/CLOSE atoms."""
    while node.tag in {'mrow', 'mstyle'}:
        elements = [child for child in node.children if isinstance(child, _MathNode)]
        if len(elements) != 1:
            break
        node = elements[0]
    return node


def _mathml_is_mo(node: _MathNode, text: str) -> bool:
    node = _mathml_unwrap(node)
    return node.tag == 'mo' and _mathml_text(node) == text


def _mathml_is_stack(node: _MathNode) -> bool:
    """A fraction without a bar: a binomial in parentheses or stacked limits."""
    node = _mathml_unwrap(node)
    return node.tag == 'mfrac' and (node.attrs.get('linethickness') or '').strip() in {
        '0', '0px', '0pt', '0em', '0.0',
    }


def _mathml_space(node: _MathNode) -> str:
    width = (node.attrs.get('width') or '').strip()
    em = _MATHML_NAMED_SPACES.get(width)
    if em is None:
        match = re.fullmatch(r'(-?\d*\.?\d+)\s*(em|ex|px|pt)?', width)
        if not match:
            return ' '
        value = float(match.group(1))
        em = value * {'ex': 0.5, 'px': 1 / 16, 'pt': 1 / 10}.get(match.group(2) or 'em', 1)
    if em <= 0:
        return ''
    if em < 0.25:
        return r'\,'
    if em < 0.75:
        return r'\;'
    return r'\quad ' if em < 1.5 else r'\qquad '


# The space after a list comma: a space in the formula, none in an index
# («S₍m,n₎»), where it is dropped.
_MATHML_LIST_SPACE = '\x1e'


def _mathml_script(tex: str) -> str:
    return tex.replace(_MATHML_LIST_SPACE, '')


def _mathml_is_list_comma(elements: list[_MathNode], i: int) -> bool:
    """A comma that MathJax spaces as a list separator: «a₁, a₂, a₃».

    3{,}14 comes as one <mn>. An unbraced 0,81 is a bare comma between two
    numbers, read as a decimal unless a number has commas on both sides
    («1, 2, 3»).
    """
    def is_comma(index: int) -> bool:
        return 0 <= index < len(elements) and elements[index].tag == 'mo' \
            and _mathml_text(elements[index]) == ','

    def is_number(index: int) -> bool:
        return 0 <= index < len(elements) and elements[index].tag == 'mn'

    if not is_comma(i) or i + 1 >= len(elements) or elements[i + 1].tag in {'mtext', 'mspace'}:
        return False
    if is_number(i - 1) and is_number(i + 1):
        return is_comma(i - 2) or is_comma(i + 2)
    return True


def _mathml_row(elements: list[_MathNode]) -> str:
    parts: list[str] = []
    i = 0
    while i < len(elements):
        # ( stack ) is \binom, which the cleaner writes as C(n, k).
        if (
            i + 2 < len(elements)
            and _mathml_is_mo(elements[i], '(')
            and _mathml_is_stack(elements[i + 1])
            and _mathml_is_mo(elements[i + 2], ')')
        ):
            stack = _mathml_unwrap(elements[i + 1])
            rows = [_mathml_to_tex(child) for child in stack.children if isinstance(child, _MathNode)]
            rows += [''] * (2 - len(rows))
            parts.append(f'{{\\binom {{{rows[0]}}}{{{rows[1]}}}}}')
            i += 3
            continue
        parts.append(_mathml_to_tex(elements[i]))
        if _mathml_is_list_comma(elements, i):
            parts.append(_MATHML_LIST_SPACE)
        i += 1
    # A system of equations: { followed by a table and an empty closing fence.
    if (
        len(elements) >= 2
        and _mathml_is_mo(elements[0], '{')
        and any(_mathml_unwrap(element).tag == 'mtable' for element in elements[1:])
        and not _mathml_is_mo(elements[-1], '}')
    ):
        tail = parts[-1] if _mathml_is_mo(elements[-1], '') else None
        body = parts[1:-1] if tail is not None else parts[1:]
        return r'\left\{' + ''.join(body) + r'\right.'
    return ''.join(parts)


def _mathml_to_tex(node: _MathNode) -> str:
    """Rebuild TeX source from a native MathML tree (no alttext)."""
    tag = node.tag
    if tag in _MATHML_SKIPPED:
        return ''
    elements = [child for child in node.children if isinstance(child, _MathNode)]
    # Converted on demand: a row converts its own children, and converting
    # them here as well would double the work at every level of nesting.
    converted: dict[int, str] = {}

    def arg(index: int) -> str:
        if index >= len(elements):
            return ''
        if index not in converted:
            converted[index] = _mathml_to_tex(elements[index])
        return converted[index]

    if tag in {'mi', 'mn', 'mo'}:
        # Drop invisible function application / times / separator / plus.
        # NFC folds a negation overlay into one sign: «=\u0338» is «≠»; left
        # apart, the tokenizer drops the overlay and «≠ 0» reads «= 0».
        text = unicodedata.normalize('NFC', re.sub('[\u2061-\u2064]', '', _mathml_text(node)))
        # A function name (sin, tg, det, lim) comes as <mi> or as <mo>.
        if tag != 'mn' and len(text) > 1 and text.isalpha():
            if text in _TEX_FUNCTION_COMMANDS:
                return f'\\{text} '
            return f'\\operatorname{{{text}}}'
        tex = ''.join(
            f'\\{_MATHML_TEX_COMMANDS[char]} ' if char in _MATHML_TEX_COMMANDS
            else _MATHML_TEX_ESCAPES.get(char, char)
            for char in text
        )
        variant = _MATHML_VARIANT_COMMANDS.get(node.attrs.get('mathvariant') or '')
        if variant and text.isascii() and text.isalnum():
            return f'{{\\{variant} {{{tex}}}}}'
        return tex
    if tag in {'mtext', 'ms'}:
        text = re.sub(r'\s+', ' ', _mathml_text(node).replace('\u00a0', ' '))
        if not text.strip():
            return ' '
        text = ''.join(_MATHML_TEX_ESCAPES.get(char, char) for char in text)
        return f'\\text{{{text}}}'
    if tag == 'mspace':
        return _mathml_space(node)
    if tag == 'semantics':
        return arg(0)
    if tag in {'msup', 'msub', 'msubsup', 'mover', 'munder', 'munderover'}:
        base = arg(0).rstrip()
        # A lone symbol, function or accent stays bare: the cleaner reads a
        # braced {\prod}_{n} after a fraction as a product with it.
        if not elements or _mathml_unwrap(elements[0]).tag not in {'mi', 'mn', 'mo', 'mover', 'munder'}:
            base = f'{{{base}}}'
    if tag in {'msup', 'msubsup'}:
        # Primes are superscripts in MathML; TeX writes them after the base.
        sup = elements[-1] if len(elements) == (2 if tag == 'msup' else 3) else None
        mark = _mathml_text(sup) if sup is not None else ''
        if mark and set(mark) <= set("′″‴'"):
            base += mark.replace('′', "'").replace('″', "''").replace('‴', "'''")
            return base if tag == 'msup' else f'{base}_{{{arg(1)}}}'
    if tag in {'msup', 'msub', 'msubsup'}:
        # mhchem's \ce{^3_2He} first prints a script made of phantoms only:
        # an empty index is no index, not «₍₎».
        scripts = [arg(1), ''] if tag == 'msub' else ['', arg(1)] if tag == 'msup' else [arg(1), arg(2)]
        sub, sup = (_mathml_script(script) if script.strip() else '' for script in scripts)
        sub = f'_{{{sub}}}' if sub else ''
        sup = f'^{{{sup}}}' if sup else ''
        if not base.strip('{}').strip():
            # Prescripts of a nuclide: mass over charge, written ³₂He.
            return sup + sub
        return base + sub + sup
    if tag == 'mfrac':
        if _mathml_is_stack(node):
            # \atop under a big operator: the cleaner joins the rows with «, ».
            return f'{{{{{arg(0)}}}\\atop {{{arg(1)}}}}}'
        return f'\\frac{{{arg(0)}}}{{{arg(1)}}}'
    if tag == 'msqrt':
        return f'\\sqrt{{{_mathml_row(elements)}}}'
    if tag == 'mroot':
        return f'\\sqrt[{arg(1)}]{{{arg(0)}}}'
    if tag in {'mover', 'munder', 'munderover'}:
        mark = _mathml_text(elements[1]) if len(elements) > 1 else ''
        if tag == 'mover' and mark in _MATHML_OVER_ACCENTS:
            return f'\\{_MATHML_OVER_ACCENTS[mark]}{{{arg(0)}}}'
        if tag == 'munder' and mark in _MATHML_UNDER_ACCENTS:
            return f'\\{_MATHML_UNDER_ACCENTS[mark]}{{{arg(0)}}}'
        if tag in {'mover', 'munderover'} and _mathml_text(elements[0]) in _TEX_ANNOTATED_ARROWS:
            # A reaction condition over (and under) an arrow: «→ (t°)», as
            # \overset reads; the line under it follows after a comma.
            label = arg(1) if tag == 'mover' else ', '.join(filter(None, (arg(2), arg(1))))
            return f'\\overset{{{label}}}{{{base}}}'
        if tag == 'mover':
            return f'{base}^{{{_mathml_script(arg(1))}}}'
        if tag == 'munder':
            return f'{base}_{{{_mathml_script(arg(1))}}}'
        return f'{base}_{{{_mathml_script(arg(1))}}}^{{{_mathml_script(arg(2))}}}'
    if tag == 'mtable':
        rows = [' & '.join(_mathml_to_tex(cell) for cell in row.children
                           if isinstance(cell, _MathNode) and cell.tag == 'mtd')
                for row in elements if row.tag in {'mtr', 'mlabeledtr'}]
        return '\\begin{matrix}' + ' \\\\ '.join(rows) + '\\end{matrix}'
    if tag == 'mfenced':
        opener = node.attrs.get('open', '(')
        closer = node.attrs.get('close', ')')
        separator = (node.attrs.get('separators') or ',').strip()[:1]
        return opener + separator.join(arg(i) for i in range(len(elements))) + closer
    # math, mrow, mstyle, mpadded, menclose, merror, mtd and anything unknown.
    return _mathml_row(elements)


class _WikiExtractHTMLParser(HTMLParser):
    """Convert parsed article HTML to plaintext while retaining block structure.

    The input is ``action=parse`` HTML. TextExtracts used to drop every
    ``div``, table and figure on Wikipedia's side, which also dropped the
    ``{{Цитата}}`` blocks; the same filtering is done here, except that
    quotations, poems and quote boxes are kept and wrapped in QUOTE_START /
    QUOTE_END. Data tables, collapsed blocks and code listings are kept too,
    between the block markers of the tokenizer.
    """

    _SKIP_TAGS = {
        'script', 'style', 'noscript', 'svg', 'figure', 'figcaption',
        'input', 'img', 'audio', 'video', 'rt', 'rp',
    }
    # Tables with data become grids. A column layout table ({{Колонки}}) and
    # a bare table framing a quotation, formula or list are transparent: their
    # cells are ordinary blocks. Infoboxes, navboxes, the climate template and
    # template layouts (role="presentation": family trees, element boxes) stay
    # out. A bare table with more than _BARE_TABLE_MAX_CELLS cells in a row is
    # a drawn tree or unmarked data and is dropped when it closes.
    _DATA_TABLE_CLASSES = {'wikitable', 'standard', 'simple', 'sortable'}
    _LAYOUT_TABLE_CLASSES = {'ts-col-begin'}
    _SKIP_TABLE_CLASSES = {'infobox', 'navbox-inner', 'ts-Климат_местности', 'metadata'}
    # A list of episodes or a census can run to tens of thousands of
    # characters and push the prose after it past MAX_BODY_CHARS. Rows after
    # this much table text are left out; the first rows show what it holds.
    _TABLE_MAX_CHARS = 2500
    _BARE_TABLE_MAX_CELLS = 1
    # Openers after which a block boundary adds no line break of its own.
    _BLOCK_OPENERS = (
        QUOTE_START, '\u2028', TABLE_START, TABLE_CAPTION, TABLE_ROW, TABLE_CELL,
        TABLE_HEADER_CELL, DETAILS_START, CODE_START, BLOCK_ATTR_SEP,
    )
    _SKIP_CLASSES = {
        'reference', 'mw-editsection', 'noprint', 'references', 'gallery',
        'error', 'nomobile', 'noexcerpt', 'sortkey', 'reflist', 'refbegin',
        # Foreign-language original under a translated quotation.
        'ts-oq',
        # «(недоступная ссылка)», «(англ.)» after a source, «МФА (чеш.)».
        'ref-info',
        # Editorial notes: [кем?], [прояснить], [значимость факта?].
        'ts-fix-template',
        # {{coord}} prints degrees-minutes, then decimal degrees and a
        # machine-readable pair that the site stylesheet hides.
        'geo-multi-punct', 'geo-dec',
    }
    # Divs that carry article text: the parser wrapper, section headings, the
    # ruwiki quotation template around its <blockquote> and multi-column lists.
    # A div without a class is an indent template ({{отступ}}) around a
    # sentence's continuation, e.g. a list of numbers after «начинается так:».
    _KEEP_DIV_CLASSES = {
        'mw-parser-output', 'mw-heading', 'ts-Цитата', 'columns', 'div-col', 'mw-highlight',
        'plainlist', 'ts-col-float',
    }
    _BLOCK_DIV_CLASSES = {'columns', 'div-col', 'plainlist', 'ts-col-float'}
    # <poem> and {{Врезка}} (a side box with a quotation and its author).
    _QUOTE_DIV_CLASSES = {'poem', 'ts-Врезка'}
    # {{Врезка}} also frames navigation lists and digit dumps (1000 digits of
    # π): a box where under half of the text is Cyrillic is not a quotation.
    _BOX_DIV_CLASS = 'ts-Врезка'
    _BOX_MIN_CYRILLIC = 0.5
    # {{Скрытый блок}}: a title and the collapsed content.
    _DETAILS_DIV_CLASS = 'ts-Скрытый_блок'
    _SUMMARY_DIV_CLASS = 'ts-Скрытый_блок-title'
    _DETAILS_CONTENT_DIV_CLASS = 'mw-collapsible-content'
    _PHONOS_BUTTON_CLASS = 'ext-phonos-PhonosButton'
    _PHONOS_LABEL_CLASS = 'oo-ui-labelElement-label'
    _PHONOS_GENERIC_LABELS = frozenset({
        'произношение', 'слушать', 'прослушать', 'аудио', 'listen', 'pronunciation',
    })
    _VOID_TAGS = {
        'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
        'link', 'meta', 'param', 'source', 'track', 'wbr',
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.list_markers: list[str] = []
        self.skip_depth = 0
        self.heading_level: int | None = None
        self.definition_term_active = False
        # First part index of each open <li>/<dt>/<dd>, after its marker's
        # line break: an item left with only its marker is dropped on close.
        self.item_starts: list[int] = []
        self.quote_depth = 0
        # One entry per open kept div: the block it opened ('quote', 'box',
        # 'details', 'summary') or ''.
        self.div_roles: list[str] = []
        # First part index of each open {{Врезка}}.
        self.box_starts: list[int] = []
        # One entry per open kept table: 'data', 'layout' or 'bare'.
        self.tables: list[str] = []
        # For each open bare table: [first part index, cells in the current
        # row, most cells in a row so far].
        self.bare_tables: list[list[int]] = []
        self.table_chars = 0
        # Inside an open {{Скрытый блок}} whose title has not ended yet.
        self.summary_pending = False
        self.in_code = False
        # Open <sup>/<sub>/<span>: (tag, first part index, <br> part index).
        # A span is tracked only as the {{Su}} stack of a superscript over a
        # subscript (an inline-block with a <br>), as in an ion O₃⁻.
        self.scripts: list[tuple[str, int, int | None] | None] = []
        # Source newlines after a quoted <br> or at the start of a quote are
        # layout only; the line break itself is already in parts.
        self.strip_leading_space = False
        # Open elements of a native MathML formula being collected.
        self.math_stack: list[_MathNode] = []
        # A native formula written display="block".
        self.math_block = False
        # Formulas emitted so far, and the part index of the last one.
        self.math_count = 0
        self.math_part = -1
        self.math_text = ''
        # Open <center>/<p>/<dd> that may hold a formula on a line of its own:
        # (tag, first part index, math_count at the start). None marks one
        # that cannot (inside a data table).
        self.display_candidates: list[tuple[str, int, int] | None] = []

    def _ensure_newlines(self, count: int) -> None:
        # HTML extracts can contain hundreds of list items and long tables.
        # Joining all accumulated text at every block boundary made conversion
        # quadratic in the size of the article.
        if 'data' in self.tables:
            # A table row is one line: blocks inside a cell are line breaks.
            self._rstrip_parts()
            if self.parts and not self.parts[-1].endswith(self._BLOCK_OPENERS):
                self.parts.append('\u2028')
                self.strip_leading_space = True
            return
        trailing = 0
        for part in reversed(self.parts):
            if part.endswith(self._BLOCK_OPENERS):
                # A block edge and a poem line break already separate blocks.
                return
            suffix = part[len(part.rstrip('\n')):]
            trailing += len(suffix)
            if len(suffix) != len(part):
                break
        if trailing < count:
            self.parts.append('\n' * (count - trailing))

    def _rstrip_parts(self) -> None:
        while self.parts:
            stripped = self.parts[-1].rstrip()
            if stripped:
                self.parts[-1] = stripped
                return
            self.parts.pop()

    def handle_starttag(self, tag: str, attrs) -> None:
        attrs = dict(attrs)
        if self.math_stack:
            node = _MathNode(tag, attrs)
            self.math_stack[-1].children.append(node)
            self.math_stack.append(node)
            return
        classes = set((attrs.get('class') or '').split())
        if self.skip_depth:
            if tag not in self._VOID_TAGS:
                self.skip_depth += 1
            return
        # A collapsed block inside a table cell stays a plain div: the
        # table row is one line and the block's content is paragraphs.
        opens_details = (
            tag == 'div' and self._DETAILS_DIV_CLASS in classes
            and not self.in_code and 'data' not in self.tables
        )
        details_div = opens_details or bool(
            'details' in self.div_roles
            and classes & {self._SUMMARY_DIV_CLASS, self._DETAILS_CONTENT_DIV_CLASS}
        )
        skipped_div = (
            tag == 'div'
            and not self.quote_depth
            and not classes & (self._KEEP_DIV_CLASSES | self._QUOTE_DIV_CLASSES)
            and not details_div
            and classes
        )
        skipped_table = tag == 'table' and (
            'data' in self.tables
            or bool(classes & self._SKIP_TABLE_CLASSES)
            or (not classes and attrs.get('role') == 'presentation')
            or bool(classes) and not classes & (self._DATA_TABLE_CLASSES | self._LAYOUT_TABLE_CLASSES)
        )
        skipped_row = (
            tag == 'tr' and 'data' in self.tables and self.table_chars > self._TABLE_MAX_CHARS
        )
        # Sortable wiki tables put a hidden sort key before the visible cell
        # text. Reading both repeats names and roles in the article extract.
        # Outside tables, a hidden span can contain the only textual MathML
        # representation; its visible counterpart is an image we discard.
        hidden = 'data' in self.tables and (
            'hidden' in attrs or bool(re.search(
                r'(?:^|;)\s*display\s*:\s*none\b', attrs.get('style') or '', re.IGNORECASE,
            ))
        )
        # An audio button (Phonos) is «noexcerpt», but its label is the
        # foreign word itself: «(швед. Sverige)», «(арм. Երևան)».
        skipped_classes = classes & self._SKIP_CLASSES
        if self._PHONOS_BUTTON_CLASS in classes:
            skipped_classes = skipped_classes - {'noexcerpt'}
        if (
            tag in self._SKIP_TAGS or skipped_classes
            or skipped_div or skipped_table or skipped_row or hidden
        ):
            if tag not in self._VOID_TAGS:
                self.skip_depth = 1
            return
        if tag == 'math':
            # Older MathML carries the canonical TeX in alttext; keep that form
            # for the formula cleaner. Native MathML (ruwiki since 2026) has no
            # alttext, so its tree is collected and rebuilt as TeX on close.
            block = (attrs.get('display') or '').strip() == 'block'
            if attrs.get('alttext'):
                self._append_formula(attrs['alttext'], block=block)
                self.skip_depth = 1
            else:
                self.math_stack = [_MathNode(tag, attrs)]
                self.math_block = block
            return
        opens_quote = tag == 'blockquote' or (
            tag == 'div' and bool(classes & self._QUOTE_DIV_CLASSES)
        )
        if tag == 'div':
            role = 'quote' if opens_quote else ''
            if opens_quote and self._BOX_DIV_CLASS in classes:
                role = 'box'
                self.box_starts.append(len(self.parts))
            if opens_details:
                role = 'details'
                self._ensure_newlines(2)
                opened = '' if 'mw-collapsed' in classes else 'open' + BLOCK_ATTR_SEP
                self.parts.append(DETAILS_START + opened)
                self.summary_pending = True
                self.strip_leading_space = True
            elif self.summary_pending and self._SUMMARY_DIV_CLASS in classes:
                role = 'summary'
            elif self.summary_pending and self._DETAILS_CONTENT_DIV_CLASS in classes:
                self._end_summary()
            self.div_roles.append(role)
            if role in {'details', 'summary'}:
                return
        elif tag == 'table':
            kind = 'data' if classes & self._DATA_TABLE_CLASSES else 'layout' if classes else 'bare'
            self._ensure_newlines(2)
            self.tables.append(kind)
            if kind == 'bare':
                self.bare_tables.append([len(self.parts), 0, 0])
            if kind == 'data':
                self.parts.append(TABLE_START)
                self.table_chars = 0
            return
        elif 'data' in self.tables and tag in {'caption', 'tr', 'td', 'th'}:
            if tag == 'caption':
                self.parts.append(TABLE_CAPTION)
            elif tag == 'tr':
                self._rstrip_parts()
                self.parts.append(TABLE_ROW)
            else:
                spans = [attrs.get('colspan') or '1', attrs.get('rowspan') or '1']
                spans = [span.strip() if span.strip().isdigit() else '1' for span in spans]
                marker = TABLE_HEADER_CELL if tag == 'th' else TABLE_CELL
                self._rstrip_parts()
                attr = ','.join(spans) + BLOCK_ATTR_SEP if spans != ['1', '1'] else ''
                self.parts.append(marker + attr)
            self.strip_leading_space = True
            return
        elif tag in {'tr', 'td', 'th'} and self.tables:
            # A row or cell of a layout or bare table.
            if self.tables[-1] == 'bare':
                counts = self.bare_tables[-1]
                counts[1] = 0 if tag == 'tr' else counts[1] + 1
                counts[2] = max(counts[2], counts[1])
            if tag != 'tr':
                self._ensure_newlines(2)
            return
        elif tag == 'pre' and not self.in_code:
            self._ensure_newlines(2)
            self.parts.append(CODE_START)
            self.in_code = True
            self.strip_leading_space = False
            return
        elif tag in {'sup', 'sub'}:
            self.scripts.append((tag, len(self.parts), None))
        elif tag == 'span' and self._PHONOS_LABEL_CLASS in classes:
            self.scripts.append(('phonos', len(self.parts), None))
        elif tag == 'span':
            stacked = 'inline-block' in (attrs.get('style') or '').replace(' ', '')
            self.scripts.append(('span', len(self.parts), None) if stacked else None)
        if opens_quote:
            if not self.quote_depth:
                self._ensure_newlines(2)
                self.parts.append(QUOTE_START)
                self.strip_leading_space = True
            self.quote_depth += 1
        elif tag in {'h2', 'h3', 'h4', 'h5', 'h6'}:
            self.heading_level = int(tag[1])
            self._ensure_newlines(2)
            self.parts.append('=' * self.heading_level + ' ')
        elif tag == 'p' or (tag == 'div' and (
            self.quote_depth or not classes or classes & self._BLOCK_DIV_CLASSES
        )):
            # Inside a quotation a div is a poem or the attribution line.
            self._ensure_newlines(2)
            if tag == 'p':
                self._open_display_candidate(tag)
        elif tag == 'center':
            # A centered line: a formula alone in it is a display formula.
            self._ensure_newlines(2)
            self._open_display_candidate(tag)
        elif tag in {'ul', 'ol'}:
            self.list_markers.append('*' if tag == 'ul' else '#')
        elif tag == 'li':
            self._ensure_newlines(1)
            self.item_starts.append(len(self.parts))
            if 'data' in self.tables:
                self.parts.append('• ')
            else:
                self.parts.append(''.join(self.list_markers) + ' ')
        elif tag == 'dl':
            self._ensure_newlines(1)
        elif tag == 'dt':
            # A term opens a group: a paragraph of its own with its descriptions.
            self._ensure_newlines(2)
            self.item_starts.append(len(self.parts))
            self.parts.append('; ')
            self.definition_term_active = True
        elif tag == 'dd':
            self._ensure_newlines(1)
            self.item_starts.append(len(self.parts))
            # Opened before the marker: a description of a term is not a
            # display formula, its «: » is text before the formula.
            self._open_display_candidate(tag)
            self.parts.append(': ' if self.definition_term_active else '')
            self.definition_term_active = False
        elif tag == 'br':
            if self.scripts and self.scripts[-1] and self.scripts[-1][0] == 'span':
                name, start, _ = self.scripts[-1]
                self.scripts[-1] = (name, start, len(self.parts))
            elif self.in_code:
                self.parts.append('\u2028')
            elif 'data' in self.tables:
                self._ensure_newlines(1)
            elif self.quote_depth:
                # Verse lines stay lines; prose cleanup joins plain newlines.
                self._rstrip_parts()
                self.parts.append('\u2028')
                self.strip_leading_space = True
            else:
                self.parts.append('\n')

    def handle_startendtag(self, tag: str, attrs) -> None:
        # Parser HTML writes <br /> and <link />; a void tag has no end to
        # count against skip_depth.
        self.handle_starttag(tag, attrs)
        if tag not in self._VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.math_stack:
            # Pop up to the matching element; an unclosed child is closed too.
            for depth in range(len(self.math_stack) - 1, -1, -1):
                if self.math_stack[depth].tag == tag:
                    del self.math_stack[depth + 1:]
                    break
            else:
                return
            node = self.math_stack.pop()
            if not self.math_stack:
                tex = _mathml_to_tex(node).replace(_MATHML_LIST_SPACE, ' ').strip()
                if tex:
                    self._append_formula(f'{{\\displaystyle {tex}}}', block=self.math_block)
                self.math_block = False
            return
        if tag in self._VOID_TAGS:
            return
        if self.skip_depth:
            self.skip_depth -= 1
            return
        if tag in {'sup', 'sub', 'span'} and self.scripts:
            script = self.scripts.pop()
            if script and script[0] == 'phonos':
                # A button labelled «произношение» or «(слушать)» names no word.
                label = ''.join(self.parts[script[1]:]).strip(' \u00a0()[]').casefold()
                if label in self._PHONOS_GENERIC_LABELS:
                    del self.parts[script[1]:]
            elif script:
                self._close_script(*script)
        closes_quote = tag == 'blockquote'
        if tag == 'div' and self.div_roles:
            role = self.div_roles.pop()
            closes_quote = role in {'quote', 'box'}
            if role == 'summary':
                self._end_summary()
                return
            if role == 'details':
                self._end_summary()
                self._rstrip_parts()
                self.parts.append(DETAILS_END)
                self._ensure_newlines(2)
                return
        if tag == 'table' and self.tables:
            kind = self.tables.pop()
            if kind == 'data':
                self._rstrip_parts()
                self.parts.append(TABLE_END)
            elif kind == 'bare':
                start, _, widest = self.bare_tables.pop()
                if widest > self._BARE_TABLE_MAX_CELLS:
                    del self.parts[start:]
            self._ensure_newlines(2)
            return
        if 'data' in self.tables and tag in {'caption', 'td', 'th'}:
            self._rstrip_parts()
            return
        if tag == 'pre' and self.in_code:
            self._rstrip_parts()
            self.parts.append(CODE_END)
            self.in_code = False
            self._ensure_newlines(2)
            return
        if closes_quote and self.quote_depth:
            self.quote_depth -= 1
            if not self.quote_depth:
                self._rstrip_parts()
                if self.parts and self.parts[-1].endswith(QUOTE_START):
                    self.parts[-1] = self.parts[-1][:-len(QUOTE_START)]
                else:
                    self.parts.append(QUOTE_END)
                self._ensure_newlines(2)
            if tag == 'div' and role == 'box':
                self._drop_box_without_prose(self.box_starts.pop())
        elif tag in {'h2', 'h3', 'h4', 'h5', 'h6'} and self.heading_level:
            self.parts.append(' ' + '=' * self.heading_level)
            self.heading_level = None
            self._ensure_newlines(2)
        elif tag in {'p', 'div', 'center'}:
            if tag != 'div':
                self._close_display_candidate(tag)
            self._ensure_newlines(2)
        elif tag in {'li', 'dt', 'dd'}:
            if tag == 'dd':
                self._close_display_candidate(tag)
            self._drop_empty_item()
            self._ensure_newlines(1)
        elif tag in {'ul', 'ol'} and self.list_markers:
            self.list_markers.pop()
            self._ensure_newlines(1)

    def _append_formula(self, tex: str, *, block: bool) -> None:
        if block and 'data' not in self.tables:
            self._ensure_newlines(2)
            self.parts.append(DISPLAY_START + tex + DISPLAY_END)
            self._ensure_newlines(2)
        else:
            self.parts.append(tex)
        self.math_count += 1
        self.math_part = len(self.parts) - 1
        self.math_text = self.parts[-1]
        # A formula opening a cell is its text: the space after it stays
        # («a и b — катеты»).
        self.strip_leading_space = False

    def _open_display_candidate(self, tag: str) -> None:
        if 'data' in self.tables:
            self.display_candidates.append(None)
        else:
            self.display_candidates.append((tag, len(self.parts), self.math_count))

    def _close_display_candidate(self, tag: str) -> None:
        # Unclosed <p>s are common: an end tag closes the nearest open one of
        # its kind and drops those opened inside it.
        for depth in range(len(self.display_candidates) - 1, -1, -1):
            candidate = self.display_candidates[depth]
            if candidate is not None and candidate[0] == tag:
                break
        else:
            return
        del self.display_candidates[depth:]
        _, start, count = candidate
        if self.math_count != count + 1 or not start <= self.math_part < len(self.parts):
            return
        formula = self.parts[self.math_part]
        if formula != self.math_text or DISPLAY_START in formula:
            return
        before = ''.join(self.parts[start:self.math_part])
        after = ''.join(self.parts[self.math_part + 1:])
        punctuation = after.strip(' \t\n\u00a0')
        if before.strip(' \t\n\u00a0') or not re.fullmatch(r'[.,;:!?]?', punctuation):
            return
        self.parts[start:] = [before, DISPLAY_START + formula + punctuation + DISPLAY_END]
        self.math_part = start + 1
        self.math_text = self.parts[-1]

    def _drop_empty_item(self) -> None:
        # ru.wikipedia renders a stray `*` line as <li class="mw-empty-elt">
        # and a bare `;` as an empty <dt>; left in, they show as lone markers.
        if not self.item_starts:
            return
        start = self.item_starts.pop()
        if start > len(self.parts):
            return
        if not ''.join(self.parts[start:]).strip(' \n*#;:•'):
            del self.parts[start:]

    def _drop_box_without_prose(self, start: int) -> None:
        text = ''.join(self.parts[start:])
        visible = [char for char in text if not char.isspace() and not '\ufdd0' <= char <= '\ufdef']
        cyrillic = sum('а' <= char.lower() <= 'я' or char in 'ёЁ' for char in visible)
        if visible and cyrillic < len(visible) * self._BOX_MIN_CYRILLIC:
            del self.parts[start:]
            self._ensure_newlines(2)

    def _end_summary(self) -> None:
        if not self.summary_pending:
            return
        self.summary_pending = False
        self._rstrip_parts()
        # Content starts on a line of its own, so a list in it is still a list.
        self.parts.append(DETAILS_SUMMARY_END + '\n\n')
        self.strip_leading_space = True

    def _close_script(self, tag: str, start: int, split: int | None) -> None:
        def script(parts: list[str], table: dict[int, str]) -> str:
            text = ''.join(parts).strip().replace('−', '-')
            translated = text.translate(table)
            if not text or any(char == source for char, source in zip(translated, text)):
                return ''
            return translated

        if tag == 'span':
            if split is None:
                return
            # {{Su}}: superscript above subscript; written subscript first.
            sup = script(self.parts[start:split], _SUPERSCRIPTS)
            sub = script(self.parts[split:], _SUBSCRIPTS)
            if sup and sub:
                self.parts[start:] = [sub + sup]
            else:
                self.parts.insert(split, ' ')
            return
        if tag == 'sup' and ''.join(self.parts[start:]).strip() in {'?', '[…]'}:
            # {{lang-ko}}, {{lang-zh}} etc. link a superscript «?» to the
            # script's article (Хангыль, Ханча) as font help; a Wikidata
            # date or place links «[…]» to more sources. Neither is text.
            del self.parts[start:]
            return
        # 10<sup>18</sup>, H<sub>2</sub>O; anything else (a footnote mark,
        # a Cyrillic word) keeps its plain text.
        rendered = script(self.parts[start:], _SUPERSCRIPTS if tag == 'sup' else _SUBSCRIPTS)
        if rendered:
            self.parts[start:] = [rendered]

    def handle_data(self, data: str) -> None:
        if self.math_stack:
            self.math_stack[-1].children.append(data)
            return
        if self.skip_depth:
            return
        if self.in_code:
            # Line breaks and indentation are the listing's own text.
            if self.parts and self.parts[-1].endswith(CODE_START):
                data = data.lstrip('\r\n')
            self.parts.append(
                data.replace('\r', '').replace('\t', '    ').replace('\n', '\u2028'),
            )
            return
        # Zero-width spaces: «Pasteur\u200b;», «з. д.\ufeff / …».
        # U+FEEF is the ruwiki tail; other Arabic presentation forms unfold.
        data = fold_displayed_compat(data.replace('\u200b', '').replace('\ufeff', ''))
        if 'data' in self.tables:
            data = data.replace('\n', ' ')
            self.table_chars += len(data.strip())
        if self.strip_leading_space:
            data = data.lstrip()
            if not data:
                return
            self.strip_leading_space = False
        self.parts.append(data)

    def text(self) -> str:
        return ''.join(self.parts).strip()


_CHECKED_ON_RE = re.compile(r'[ \t\u00a0]*Проверено[ \u00a0]\d{1,2}[ \u00a0][а-яё]+[ \u00a0]\d{4}\.')


# A collapsible wikitable with one header cell over one content cell is a
# hidden proof or note, as {{Скрытый блок}} is: «Доказательство» over the
# proof's paragraphs. A real data table has more cells and stays a table.
_COLLAPSIBLE_TABLE_RE = re.compile(
    r'<table\b[^>]*\bclass="(?P<classes>[^"]*\b(?:mw-)?collapsible\b[^"]*)"[^>]*>\s*'
    r'(?:<tbody>\s*)?<tr\b[^>]*>\s*<th\b[^>]*>(?P<title>(?:(?!<t[rdh]\b|</?table\b).)*?)</th>\s*</tr>\s*'
    r'<tr\b[^>]*>\s*<td\b[^>]*>(?P<body>(?:(?!<t[rdh]\b|</?table\b).)*?)</td>\s*</tr>\s*'
    r'(?:</tbody>\s*)?</table>',
    re.DOTALL,
)


def _collapsible_table_to_block(match: re.Match[str]) -> str:
    classes = match.group('classes').split()
    if not set(classes) & _WikiExtractHTMLParser._DATA_TABLE_CLASSES:
        # Navboxes and other collapsible frames are left out as before.
        return match.group(0)
    collapsed = ' mw-collapsed' if {'collapsed', 'mw-collapsed'} & set(classes) else ''
    return (
        f'<div class="ts-Скрытый_блок{collapsed}">'
        f'<div class="ts-Скрытый_блок-title">{match.group("title")}</div>'
        f'<div class="mw-collapsible-content"><p>{match.group("body")}</p></div></div>'
    )


def _html_extract_to_text(extract: str) -> str:
    parser = _WikiExtractHTMLParser()
    extract = _COLLAPSIBLE_TABLE_RE.sub(_collapsible_table_to_block, extract or '')
    parser.feed(extract)
    parser.close()
    text = parser.text()
    # {{Недоступная ссылка}} follows its ref-info note with a bare
    # «Проверено 27 марта 2026.» in a plain <small>.
    text = _CHECKED_ON_RE.sub('', text)
    # HTML source formatting often inserts whitespace between sibling <li>s
    # and <dt>/<dd>s; the items themselves are separated by one line break.
    return re.sub(rf'(?m)^({QUOTE_START}?[*#;:]+ [^\n]+)\n{{2,}}(?=[*#:]+ )', r'\1\n', text)


# Citation footnotes [1] / [12] — not crystallographic Miller indices [100]/[010].
_NUMERIC_FOOTNOTE_RE = re.compile(r'\[(\d{1,2})\]')
# Common ruwiki editorial / citation-needed bracket notes.
_EDITORIAL_BRACKET_RE = re.compile(
    r'\[(?:'
    r'уточнить|кто\?|когда\?|где\?|какой\?|какая\?|какое\?|какие\?|сколько\?|'
    r'источник\??|нужен\s+источник|нет\s+источника|'
    # {{Нет в источнике}}, {{Нет АИ}}: a bare <sup>[<i>…</i>]</sup>, no class.
    r'нет\s+в\s+источнике|источник\s+не\s+указан[^\]]{0,30}|нет\s+АИ[^\]]{0,30}'
    r')\]',
    re.IGNORECASE,
)
# «МФА:» or «английское произношение:», with or without the following […].
# The adjective is optional so a bare «произношение:» still matches, but a
# random word («имеет произношение») is left alone.
_PRONUNCIATION_LABEL_RE = re.compile(
    r'(?:,[ \t\u00a0]*)?'
    r'(?:'
    # «МФА (англ.)»: the language of the transcription.
    r'\bМФА\b(?:[ \t\u00a0]*\([^()\n]{1,20}\))?'
    r'|'
    r'(?:\b[А-Яа-яЁё\-]*(?:ое|ее|ая|ый|ий|ой)\b[ \t\u00a0]+)?'
    r'\bпроизношение\b'
    r')'
    # A colon, or a transcription right after the label (left to the IPA
    # bracket pass), so a bare «МФА» in prose stays.
    r'(?:[ \t\u00a0]*:[ \t\u00a0]*(?:\[[^\]]*\])?|(?=[ \t\u00a0]*\[))',
    re.IGNORECASE,
)
# A transcription between slashes, /stəˈloʊn/ (lead only: θ, β and χ are
# also Greek letters in formulas).
_IPA_SLASHES_RE = re.compile(r'[ \t\u00a0]*/[^/\n]{1,60}/')
# Language and pronunciation labels whose word or transcription is gone:
# «(швед.)», «итал.;», «местн., окс. Tolosa». A pronunciation qualifier goes
# before a comma too; a language label before a comma heads a shared word
# («пол., словац. и чеш. Karpaty»).
_LEAD_LANGUAGE_LABELS = (
    'англ|амер|брит|нем|фр|франц|исп|итал|ит|порт|лат|греч|кит|яп|кор|араб|ивр|перс|тур|'
    'укр|белор|бел|пол|чеш|словац|венг|рум|болг|серб|хорв|словен|босн|макед|алб|лит|литов|'
    'латыш|эст|фин|швед|норв|дат|исл|нидерл|голл|ирл|шотл|валл|кат|баск|галис|окс|арм|груз|'
    'азерб|каз|узб|кирг|тадж|туркм|монг|тат|башк|чуваш|якут|хинди|санскр|бенг|урду|там|'
    'вьет|малайск|тайск|суахили|амхар|африк|афр|эсп|рус|русин|идиш'
)
_PRONUNCIATION_QUALIFIERS = 'местн|произн|австрал|канад|амер|брит'
_DANGLING_LABEL_RE = re.compile(
    r'[,;]?[ \t\u00a0]*'
    rf'(?:\b(?:{_LEAD_LANGUAGE_LABELS})\.(?=[ \t\u00a0]*[;)])'
    rf'|\b(?:{_PRONUNCIATION_QUALIFIERS})\.(?=[ \t\u00a0]*[,;)]))'
)
# IPA signs that do not show up in ordinary Russian prose or in [100]/[010].
_IPA_CHAR_RE = re.compile(
    '['
    'ˈˌːˑʲʰʷ˞ʼ'
    'əɐɪʊɛɔʌæɑɒœøɨʉɵɯɤʏ'
    'ʃʒθðŋɡɾʁɕʑɸβɣχʔɫɭɲɱʋɥɬɮɹɻɽʀʙʜʢʡʕʘǀǂǁʍ'
    ']'
)
_SQUARE_BRACKET_RE = re.compile(r'\[[^\]]*\]')
_EMPTY_PAREN_RE = re.compile(r'\([ \t\u00a0]*[,.;:!?…\-—]*[ \t\u00a0]*\)')
# Ruwiki's plaintext extract puts editorial disambiguation notes in a short
# opening paragraph, followed by a blank line and the actual article lead.
# Preserve that one boundary; other blank lines may be artifacts around math.
_LEAD_NOTE_RE = re.compile(
    r'^(?:'
    r'это\s+статья\b|'
    r'не\s+следует\s+путать\b|'
    r'не\s+путать\b|'
    r'о\s+других\s+значениях\b|'
    r'по\s+другим\s+значениям\b|'
    r'термин\s+перенаправлен\b|'
    r'для\s+других\s+значений\b|'
    r'.*многозначный\s+термин[:.]?\s*$'
    r')',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class WikiArticle:
    title: str
    pageid: int
    extract: str
    truncated: bool = False
    revid: int | None = None


_TITLE_FROM_PATH = re.compile(r'^/wiki/([^?#]+)$')
_DISAMBIG_MARKERS = (
    'многозначный термин',
    'может означать',
    'может относиться',
    'список значений',
)


def title_from_user_input(raw: str) -> str:
    """Accept a bare title or ru.wikipedia.org URL."""
    text = (raw or '').strip()
    if not text:
        raise WikiFetchError('Пустой заголовок')
    if 'wikipedia.org' in text or text.startswith('http://') or text.startswith('https://'):
        parsed = urlparse(text if text.startswith(('http://', 'https://')) else '//' + text)
        host = (parsed.hostname or '').lower()
        if host and host not in {'ru.wikipedia.org', 'www.ru.wikipedia.org', 'ru.m.wikipedia.org'}:
            raise WikiFetchError('Укажите ссылку на русскую Википедию')
        if not host and parsed.scheme:
            raise WikiFetchError('Укажите ссылку на русскую Википедию')
        m = _TITLE_FROM_PATH.match(parsed.path or '')
        if m:
            return unquote(m.group(1).replace('_', ' '))
        qs = parse_qs(parsed.query or '')
        if qs.get('title'):
            return unquote(qs['title'][0].replace('_', ' '))
        raise WikiFetchError('Не удалось разобрать URL Википедии')
    return text


def _looks_like_disambiguation(extract: str) -> bool:
    head = (extract or '')[:400].lower().replace('ё', 'е')
    return any(marker in head for marker in _DISAMBIG_MARKERS)


def _normalize_section_name(name: str) -> str:
    return (name or '').strip().lower().replace('ё', 'е').rstrip('.')


def _strip_tail_sections(extract: str) -> str:
    """Drop Примечания / Ссылки / … and everything after the first such heading."""
    if not extract:
        return extract
    earliest = None
    for match in _SECTION_HEADING_RE.finditer(extract):
        name = _normalize_section_name(match.group(2))
        # Exact name, or "Ссылки …" / "Примечания и …" — not "Литературный обзор".
        is_tail = name in _TAIL_SECTION_NAMES or any(
            name == base or name.startswith(base + ' ') or name.startswith(base + ' и ')
            for base in _TAIL_SECTION_NAMES
        )
        if is_tail:
            earliest = match.start() if earliest is None else min(earliest, match.start())
    if earliest is None or earliest < MIN_BODY_CHARS:
        return extract
    return extract[:earliest].rstrip()


def _strip_empty_sections(extract: str) -> str:
    """Remove == Section == headings with no text of their own.

    A section is empty when nothing but whitespace separates its heading from
    the next heading of the same or a higher level (or the end): it held only
    a table, gallery or the like, or it was left last by truncation.
    """
    text = (extract or '').rstrip()
    removed: list[tuple[int, int]] = []
    # Walking backwards, a removed subsection leaves its parent looking at the
    # same following heading.
    next_start, next_level = len(text), 0
    for match in reversed(list(_SECTION_HEADING_RE.finditer(text))):
        level = len(match.group(1))
        if next_level <= level and not text[match.end():next_start].strip():
            removed.append((match.start(), next_start))
        else:
            next_level = level
        next_start = match.start()
    if not removed:
        return text
    kept = []
    position = len(text)
    for start, end in removed:
        kept.append(text[end:position])
        position = start
    kept.append(text[:position])
    result = ''.join(reversed(kept)).rstrip()
    # Keep if the whole article is somehow just headings (shouldn't happen).
    if not _SECTION_HEADING_RE.sub('', result).strip():
        return text
    return result


_TEX_MATH_START_RE = re.compile(r'\{\\(?:displaystyle|textstyle)\b')
_TEX_TEXT_ARROWS = (
    ('<=>', '⇌'), ('<->', '⇌'), ('->', '→'), ('<-', '←'),
    ('=>', '⇒'), ('<=', '⇐'),
)
_TEX_ANNOTATED_ARROWS = frozenset('→←↔⇌⟶⟵⟷⇒⇐⇔⟹⟸⟺↦')
_TEX_SYMBOLS = {
    'alpha': 'α', 'beta': 'β', 'gamma': 'γ', 'delta': 'δ',
    'epsilon': 'ε', 'varepsilon': 'ϵ', 'zeta': 'ζ', 'eta': 'η',
    'theta': 'θ', 'vartheta': 'ϑ', 'iota': 'ι', 'kappa': 'κ',
    'varkappa': 'ϰ', 'digamma': 'ϝ', 'Digamma': 'Ϝ',
    'lambda': 'λ', 'mu': 'μ', 'nu': 'ν', 'xi': 'ξ', 'pi': 'π',
    'varpi': 'ϖ', 'rho': 'ρ', 'varrho': 'ϱ', 'sigma': 'σ',
    'varsigma': 'ς', 'tau': 'τ', 'upsilon': 'υ', 'phi': 'φ',
    'varphi': 'ϕ', 'chi': 'χ', 'psi': 'ψ', 'omega': 'ω',
    'Gamma': 'Γ', 'Delta': 'Δ', 'Theta': 'Θ', 'Lambda': 'Λ',
    'Xi': 'Ξ', 'Pi': 'Π', 'Sigma': 'Σ', 'Upsilon': 'Υ',
    'Phi': 'Φ', 'Psi': 'Ψ', 'Omega': 'Ω',
    'hbar': 'ℏ', 'ell': 'ℓ', 'partial': '∂', 'nabla': '∇',
    'infty': '∞', 'times': '×', 'cdot': '·', 'pm': '±', 'mp': '∓',
    'le': '≤', 'leq': '≤', 'ge': '≥', 'geq': '≥', 'neq': '≠',
    'ne': '≠', 'approx': '≈', 'equiv': '≡', 'notin': '∉',
    'nsubset': '⊄', 'nsubseteq': '⊈', 'nsupset': '⊅', 'nsupseteq': '⊉',
    'propto': '∝', 'cong': '≅', 'simeq': '≃', 'asymp': '≍', 'ni': '∋',
    'nleq': '≰', 'ngeq': '≱', 'napprox': '≉', 'nequiv': '≢',
    'in': '∈', 'to': '→', 'rightarrow': '→', 'longrightarrow': '⟶',
    'leftarrow': '←', 'longleftarrow': '⟵', 'leftrightarrow': '↔',
    'longleftrightarrow': '⟷', 'Rightarrow': '⇒', 'Longrightarrow': '⟹',
    'Leftarrow': '⇐', 'Longleftarrow': '⟸', 'Leftrightarrow': '⇔',
    'Longleftrightarrow': '⟺', 'iff': '⟺', 'implies': '⟹', 'impliedby': '⟸',
    'mapsto': '↦', 'langle': '⟨', 'rangle': '⟩',
    'uparrow': '↑', 'downarrow': '↓', 'updownarrow': '↕',
    'Uparrow': '⇑', 'Downarrow': '⇓', 'Updownarrow': '⇕',
    'cup': '∪', 'cap': '∩', 'land': '∧',
    'lor': '∨', 'degree': '°', 'circ': '∘', 'emptyset': '∅', 'colon': ':',
    'varnothing': '∅', 'nexists': '∄', 'nparallel': '∦',
    'triangle': '△', 'perp': '⊥', 'parallel': '∥', 'otimes': '⊗',
    'sim': '∼', 'subseteq': '⊆', 'mid': '∣', 'angle': '∠', 'prime': '′',
    'lvert': '|', 'rvert': '|', 'vert': '|',
    'lVert': '‖', 'rVert': '‖', 'Vert': '‖',
    'lceil': '⌈', 'rceil': '⌉', 'lfloor': '⌊', 'rfloor': '⌋',
    'll': '≪', 'leqslant': '≤', 'geqslant': '≥', 'atop': ', ',
    # Chemical equilibrium in every spelling; ⇌ is a known open symbol.
    'rightleftarrows': ' ⇌ ', 'leftrightarrows': ' ⇌ ',
    'rightleftharpoons': ' ⇌ ', 'leftrightharpoons': ' ⇌ ',
    'ldots': '…', 'cdots': '…', 'dots': '…', 'over': ' / ',
    'int': '∫', 'iint': '∬', 'iiint': '∭', 'oint': '∮',
    'sum': '∑', 'prod': '∏', 'sqrt': '√',
}
_TEX_NEGATED_SYMBOLS = {
    '=': '≠', '∈': '∉', '∋': '∌', '⊂': '⊄', '⊆': '⊈', '⊃': '⊅',
    '⊇': '⊉', '≤': '≰', '≥': '≱', '≈': '≉', '≡': '≢', '∼': '≁',
    '∥': '∦',
}
_TEX_FORMAT_COMMANDS = frozenset({
    'displaystyle', 'textstyle', 'scriptstyle', 'scriptscriptstyle',
    'limits', 'nolimits', 'left', 'right', 'middle', 'big', 'Big', 'bigg', 'Bigg',
    'bigl', 'bigr', 'Bigl', 'Bigr', 'biggl', 'biggr', 'Biggl', 'Biggr', 'quad', 'qquad',
    '!', ',', ';', ':', ' ',
})
_TEX_GROUP_COMMANDS = frozenset({
    'operatorname', 'operatorname*', 'mathrm', 'mathbf', 'mathit',
    'mathsf', 'mathtt', 'mathcal', 'mathbb', 'mathfrak', 'text', 'mbox', 'rm',
    'boldsymbol', 'bm', 'pmb',
})
_TEX_FUNCTION_COMMANDS = frozenset({
    'arg', 'cos', 'cosh', 'cot', 'coth', 'csc', 'deg', 'det', 'dim',
    'exp', 'gcd', 'hom', 'inf', 'ker', 'lg', 'lim', 'liminf', 'limsup',
    'ln', 'log', 'max', 'min', 'Pr', 'sec', 'sin', 'sinh', 'sup', 'tan',
    'tanh',
})
_TEX_BLACKBOARD_SYMBOLS = {
    **dict(zip('ABCDEFGHIJKLMNOPQRSTUVWXYZ', '𝔸𝔹ℂ𝔻𝔼𝔽𝔾ℍ𝕀𝕁𝕂𝕃𝕄ℕ𝕆ℙℚℝ𝕊𝕋𝕌𝕍𝕎𝕏𝕐ℤ')),
    **dict(zip('abcdefghijklmnopqrstuvwxyz', '𝕒𝕓𝕔𝕕𝕖𝕗𝕘𝕙𝕚𝕛𝕜𝕝𝕞𝕟𝕠𝕡𝕢𝕣𝕤𝕥𝕦𝕧𝕨𝕩𝕪𝕫')),
    **dict(zip('0123456789', '𝟘𝟙𝟚𝟛𝟜𝟝𝟞𝟟𝟠𝟡')),
}
_SUPERSCRIPTS = str.maketrans({
    **dict(zip('0123456789+-=()', '⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾')),
    **dict(zip('abcdefghijklmnoprstuvwxyz', 'ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ')),
})
_SUBSCRIPTS = str.maketrans({
    **dict(zip('0123456789+-=()', '₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎')),
    **dict(zip('aehijklmnoprstuvx', 'ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ')),
})
_SCRIPT_CHARS = '₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻ⁰¹²³⁴⁵⁶⁷⁸⁹'
# A sum, product or integral and its limits at the end of rendered text.
_BIG_OPERATOR_WITH_LIMITS_RE = re.compile(
    rf'[∑∏∫∬∭∮](?:[ {re.escape(_SCRIPT_CHARS)}]|₍[^₎]*₎|\^\([^()]*(?:\([^()]*\)[^()]*)*\))*$'
)
_SINGLE_SCRIPT_ATOM_RE = re.compile(
    # Letterlike (ℂ, ℝ) and math alphanumerics (𝐡, 𝐁) are single letters too.
    rf'^[A-Za-zΑ-Ωα-ωϵϑϖϱςℏℓ\u2100-\u214F\U0001D400-\U0001D7FF][{re.escape(_SCRIPT_CHARS)}]*$'
)


# A numerator or denominator that needs no parentheses: a number or one
# letter, with its indices: «1/3», «(a₁ + aₙ)/2», «Sₙ/n».
_FRACTION_ATOM_RE = re.compile(
    r'(?:\d+(?:[.,]\d+)?|[A-Za-zΑ-Ωα-ωϵϑϖϱςℏℓ\u2100-\u214F\U0001D400-\U0001D7FF])'
    rf'[{re.escape(_SCRIPT_CHARS.replace("₍", "").replace("₎", ""))}]*'
)


def _fraction_part(value: str) -> str:
    value = value.strip()
    if _FRACTION_ATOM_RE.fullmatch(value):
        return value
    if value.startswith('(') and value.endswith(')'):
        depth = 0
        for index, char in enumerate(value):
            depth += {'(': 1, ')': -1}.get(char, 0)
            if depth == 0:
                if index == len(value) - 1:
                    return value
                break
    return f'({value})'


def _is_rendered_fraction(value: str) -> bool:
    part = rf'(?:{_FRACTION_ATOM_RE.pattern}|\(.+\))'
    return bool(re.fullmatch(rf'{part}/{part}', value))


def _compact_numeric_script(value: str) -> str:
    """Undo operator spacing only inside a signed numeric script."""
    plain = value.replace('−', '-')
    if re.fullmatch(r'(?:[+-]\s*\d+|\d+\s*[+-]|[+-])', plain):
        return re.sub(r'\s+', '', plain)
    return value


def _tighten_script_operators(value: str) -> str:
    """Keep a fully rendered index such as ⁿ⁺¹ or ²⁻ on one baseline."""
    return re.sub(r'\s*([⁺⁻⁼₊₋₌])\s*', r'\1', value)


def _tex_group(text: str, start: int) -> tuple[str, int] | None:
    """Read a balanced {...} group, returning its contents and end offset."""
    if start >= len(text) or text[start] != '{':
        return None
    depth = 0
    for index in range(start, len(text)):
        slashes = 0
        cursor = index - 1
        while cursor >= start and text[cursor] == '\\':
            slashes += 1
            cursor -= 1
        escaped = slashes % 2 == 1
        if text[index] == '{' and not escaped:
            depth += 1
        elif text[index] == '}' and not escaped:
            depth -= 1
            if depth == 0:
                return text[start + 1:index], index + 1
    return None


def _after_fraction(text: str, start: int) -> str:
    """What separates a fraction from the TeX after it: «·», a space or nothing.

    «1/5 · (m − M)», «1/2 ∫ r² dθ»: written side by side, a bare
    denominator would take what follows.
    """
    if _starts_tex_atom(text, start):
        return ' · '
    rest = text[start:].lstrip()
    if rest.startswith(('(', '[', '\\left', '\\langle', '\\nabla', '\\partial')):
        return ' · '
    if re.match(r'\\(?:int|iint|iiint|oint|sum|prod)(?![A-Za-z])', rest):
        return ' '
    return ''


def _starts_tex_atom(text: str, start: int) -> bool:
    """Return whether a TeX fragment starts with a multiplicative atom."""
    while start < len(text) and text[start].isspace():
        start += 1
    if start >= len(text):
        return False
    if text[start].isalnum() or text[start] == '{':
        return True
    if text[start] != '\\':
        return False
    command_match = re.match(r'\\([A-Za-z]+|.)', text[start:])
    if not command_match:
        return False
    command = command_match.group(1)
    return (
        command in _TEX_GROUP_COMMANDS
        or command in _TEX_FUNCTION_COMMANDS
        or command == 'sqrt'
        or (command in _TEX_SYMBOLS and _TEX_SYMBOLS[command].isalpha())
    )


class _TexTextParser:
    """Render the common subset found in Wikipedia TextExtracts as readable text."""

    def __init__(self, text: str):
        self.text = text

    @staticmethod
    def _needs_implicit_product(previous: str) -> bool:
        if not previous or not (previous[-1].isalnum() or previous[-1] == ')'):
            return False
        final_word = re.search(r'([A-Za-z]+)$', previous)
        if final_word and final_word.group(1) in _TEX_FUNCTION_COMMANDS:
            return False
        # ∑ₖ₌₀^(∞) (a)/(b): the fraction is the summand, not a factor.
        return not _BIG_OPERATOR_WITH_LIMITS_RE.search(previous)

    def _separate_fraction(self, previous: str, fraction: str, out: list[str]) -> str:
        """A fraction after a factor gets «·»; after a function, parentheses."""
        if self._needs_implicit_product(previous):
            out.append(' · ')
            return fraction
        final_word = re.search(r'([A-Za-z]+)$', previous)
        if final_word and final_word.group(1) in _TEX_FUNCTION_COMMANDS:
            # «cos (a/R)»: the whole fraction is the argument.
            return f'({fraction})'
        return fraction

    def _argument(self, pos: int) -> tuple[str, int] | None:
        while pos < len(self.text) and self.text[pos].isspace():
            pos += 1
        if pos >= len(self.text):
            return None
        if self.text[pos] == '{':
            group = _tex_group(self.text, pos)
            if group is None:
                return None
            value, end = group
            return _TexTextParser(value).parse(), end
        if self.text[pos] == '\\':
            value, end = self._command(pos)
            return value, end
        return self.text[pos], pos + 1

    def _command(self, pos: int) -> tuple[str, int]:
        j = pos + 1
        if j < len(self.text) and self.text[j].isalpha():
            while j < len(self.text) and self.text[j].isalpha():
                j += 1
            name = self.text[pos + 1:j]
        elif j < len(self.text):
            name = self.text[j]
            j += 1
        else:
            return '\\', j

        if name == 'operatorname' and j < len(self.text) and self.text[j] == '*':
            name = 'operatorname*'
            j += 1
        if name == 'tag' and j < len(self.text) and self.text[j] == '*':
            j += 1

        if name in ('tag', 'label'):
            argument = self._argument(j)
            return '', argument[1] if argument else j
        if name in ('notag', 'nonumber'):
            return '', j
        if name in ('text', 'mbox'):
            while j < len(self.text) and self.text[j].isspace():
                j += 1
            group = _tex_group(self.text, j)
            if group:
                value, end = group
                value = re.sub(r'\\([#$%&_{}])', r'\1', value)
                value = value.replace('~', ' ')
                return re.sub(r'\s+', ' ', value).strip(), end
        if name == 'not':
            target = self._argument(j)
            if target:
                return _TEX_NEGATED_SYMBOLS.get(target[0], f'¬{target[0]}'), target[1]
            return '¬', j

        if name == 'cfrac' and j < len(self.text) and self.text[j] == '[':
            close = self.text.find(']', j + 1)
            if close >= 0 and self.text[j + 1:close].strip() in ('l', 'r'):
                j = close + 1
        if name in ('frac', 'dfrac', 'tfrac', 'cfrac'):
            numerator = self._argument(j)
            denominator = self._argument(numerator[1]) if numerator else None
            if numerator and denominator:
                return f'{_fraction_part(numerator[0])}/{_fraction_part(denominator[0])}', denominator[1]
            return name, j
        if name in ('binom', 'tbinom', 'dbinom'):
            top = self._argument(j)
            bottom = self._argument(top[1]) if top else None
            if top and bottom:
                return f'C({top[0]}, {bottom[0]})', bottom[1]
            return 'binom', j
        if name == 'substack':
            rows = self._argument(j)
            if rows:
                return rows
            return 'substack', j
        if name == 'pmod':
            modulus = self._argument(j)
            if modulus:
                return f' (mod {modulus[0]})', modulus[1]
            return 'pmod', j
        if name == 'bmod':
            return ' mod ', j
        if name in ('overset', 'underset', 'stackrel'):
            annotation = self._argument(j)
            base = self._argument(annotation[1]) if annotation else None
            if annotation and base:
                label = annotation[0].strip()
                value = base[0].strip()
                # The generic TeX spacing pass turns an oxidation state into
                # "+ 5" or "− 1". Keep it as one superscript on the element.
                label = _compact_numeric_script(label)
                if value in _TEX_ANNOTATED_ARROWS and name in ('overset', 'stackrel'):
                    # A reaction condition belongs to the arrow, rather than
                    # becoming a guessed word inside a raw ^{...} fragment.
                    label = re.sub(r'\^\([∘°]\)$', '°', label)
                    return f'{value} ({label}) ', base[1]
                if name in ('overset', 'stackrel'):
                    translated = label.translate(_SUPERSCRIPTS)
                    fully_translated = all(
                        char.isspace() or char.translate(_SUPERSCRIPTS) != char
                        for char in label
                    )
                    script = _tighten_script_operators(translated) if translated != label and fully_translated else f'^{{{label}}}'
                else:
                    translated = label.translate(_SUBSCRIPTS)
                    fully_translated = all(
                        char.isspace() or char.translate(_SUBSCRIPTS) != char
                        for char in label
                    )
                    script = _tighten_script_operators(translated) if translated != label and fully_translated else f'₍{label}₎'
                return f'{value}{script}', base[1]
            return name, j
        if name == 'sqrt':
            if j < len(self.text) and self.text[j] == '[':
                close = self.text.find(']', j + 1)
                if close >= 0:
                    index = _TexTextParser(self.text[j + 1:close]).parse()
                    radicand = self._argument(close + 1)
                    if radicand:
                        superscript = index.translate(_SUPERSCRIPTS)
                        prefix = superscript if superscript != index else f'({index})'
                        return f'{prefix}√({radicand[0]})', radicand[1]
            radicand = self._argument(j)
            if radicand:
                return f'√({radicand[0]})', radicand[1]
            return '√', j
        if name == 'ce':
            formula = self._argument(j)
            if formula:
                # mhchem writes stoichiometric counts as ordinary digits.
                rendered = re.sub(
                    r'(?<=[A-Za-z)])([0-9]+)',
                    lambda match: match.group(1).translate(_SUBSCRIPTS),
                    formula[0],
                )
                return rendered, formula[1]
        if name in _TEX_FORMAT_COMMANDS:
            return (' ' if name in ('quad', 'qquad', ',', ';', ':', ' ') else ''), j
        if name in _TEX_GROUP_COMMANDS or name in (
            'overline', 'bar', 'underline', 'vec', 'hat', 'dot', 'ddot', 'acute', 'tilde',
            'overbrace', 'underbrace',
        ):
            arg = self._argument(j)
            if not arg:
                return name, j
            if name in _TEX_GROUP_COMMANDS:
                if name == 'mathbb':
                    symbol = arg[0].strip()
                    rendered = ''.join(
                        _TEX_BLACKBOARD_SYMBOLS.get(char, char)
                        for char in symbol
                    )
                    return rendered, arg[1]
                if name in ('operatorname', 'operatorname*'):
                    return f' {arg[0].strip()} ', arg[1]
                return arg
            if name in ('overbrace', 'underbrace'):
                brace = '⏞' if name == 'overbrace' else '⏟'
                return f'{brace}({arg[0]})', arg[1]
            if name in ('dot', 'ddot') and _SINGLE_SCRIPT_ATOM_RE.fullmatch(arg[0]):
                return f"{arg[0]}{'˙' if name == 'dot' else '¨'}", arg[1]
            hat_base = arg[0].strip()
            if name == 'hat' and hat_base[:1].isalpha():
                # The circumflex goes on the letter, before its index: p̂ₓ,
                # p̂₍y₎. Keep a combining circumflex when Unicode has no
                # precomposed character (common for operator letters X and P).
                accented = unicodedata.normalize('NFC', hat_base[0] + '\u0302')
                return accented + hat_base[1:], arg[1]
            if name in ('overline', 'bar') and _SINGLE_SCRIPT_ATOM_RE.fullmatch(arg[0]):
                return f'{arg[0]}¯', arg[1]
            if name in ('overline', 'bar'):
                # A bar over a group (\overline{1,N+1}, a range of indices).
                return f'‾({arg[0]})', arg[1]
            if name == 'underline' and _SINGLE_SCRIPT_ATOM_RE.fullmatch(arg[0]):
                return f'{arg[0]}\u0332', arg[1]
            if name == 'underline':
                # A line under a group: an inferior ovary G₍_(5 − ∞)₎.
                return f'_({arg[0]})', arg[1]
            if name == 'vec' and _SINGLE_SCRIPT_ATOM_RE.fullmatch(arg[0]):
                return f'{arg[0]}⃗', arg[1]
            return f'{name}({arg[0]})', arg[1]
        if name == 'begin' or name == 'end':
            env = self._argument(j)
            if not env:
                return '', j
            end = env[1]
            if name == 'begin' and env[0] == 'array':
                # The required array column specification (for example {cc}
                # or {|c|r|}) controls layout and is not part of the formula.
                column_spec = self._argument(end)
                if column_spec:
                    end = column_spec[1]
            wrappers = {
                'pmatrix': ('(', ')'),
                'bmatrix': ('[', ']'),
                'Bmatrix': ('{', '}'),
                'vmatrix': ('|', '|'),
                'Vmatrix': ('‖', '‖'),
                'cases': ('{', ''),
            }
            if env[0] in wrappers:
                return wrappers[env[0]][0 if name == 'begin' else 1], end
            return '', end
        if name == '\\':
            if re.match(r'\s*\\end\s*\{', self.text[j:]):
                return '', j
            return '; ', j
        if name in ('{', '}'):
            return name, j
        if name == '.':
            return '', j
        if name == '&':
            return ' ', j
        if name in ('lvert', 'lVert', 'vert'):
            while j < len(self.text) and self.text[j].isspace():
                j += 1
            return _TEX_SYMBOLS[name], j
        if name in ('rvert', 'rVert'):
            return _TEX_SYMBOLS[name], j
        if name in _TEX_SYMBOLS:
            return _TEX_SYMBOLS[name], j
        if name in _TEX_FUNCTION_COMMANDS:
            # TeX function commands are words, so keep them token-separated
            # from adjacent variables even when the source has no whitespace.
            return f' {name} ', j
        # Unknown commands remain legible instead of disappearing or leaking a slash.
        return name, j

    def parse(self) -> str:
        # Plain TeX fractions occur in Wikipedia extracts as `{a \over b}`.
        # The primitive applies to the surrounding group, so preserve both
        # sides as explicit grouped fractions instead of an ambiguous slash.
        depth = 0
        over = None
        cursor = 0
        while cursor < len(self.text):
            if self.text[cursor] == '{':
                group = _tex_group(self.text, cursor)
                if group:
                    cursor = group[1]
                    continue
                depth += 1
            elif self.text[cursor] == '}':
                depth = max(0, depth - 1)
            elif depth == 0 and self.text.startswith('\\over', cursor):
                end = cursor + len('\\over')
                if end == len(self.text) or not self.text[end].isalpha():
                    over = cursor
                    break
            cursor += 1
        if over is not None:
            numerator = _TexTextParser(self.text[:over]).parse()
            denominator = _TexTextParser(self.text[over + len('\\over'):]).parse()
            if numerator and denominator:
                return f'{_fraction_part(numerator)}/{_fraction_part(denominator)}'
        out: list[str] = []
        i = 0
        while i < len(self.text):
            arrow = next(
                ((source, replacement) for source, replacement in _TEX_TEXT_ARROWS
                 if self.text.startswith(source, i)),
                None,
            )
            if arrow:
                source, replacement = arrow
                out.append(f' {replacement} ')
                i += len(source)
                continue
            ch = self.text[i]
            if ch == '\\':
                tight_space = self.text.startswith(r'\!', i)
                if tight_space:
                    while out and out[-1].isspace():
                        out.pop()
                previous = ''.join(out).rstrip()
                is_closing_bar = any(
                    self.text.startswith(command, i)
                    for command in (r'\rvert', r'\rVert')
                )
                value, i = self._command(i)
                if tight_space:
                    while i < len(self.text) and self.text[i].isspace():
                        i += 1
                fraction = _is_rendered_fraction(value)
                if fraction:
                    value = self._separate_fraction(previous, value, out)
                if is_closing_bar:
                    while out and out[-1].isspace():
                        out.pop()
                out.append(value)
                if fraction:
                    out.append(_after_fraction(self.text, i))
                continue
            if ch == '{':
                group = _tex_group(self.text, i)
                if group is None:
                    # Incomplete TextExtracts occasionally end mid-formula.
                    # Parse the available fragment without letting it leak TeX.
                    out.append(_TexTextParser(self.text[i + 1:]).parse())
                    break
                value, i = group
                rendered_group = _TexTextParser(value).parse()
                previous = ''.join(out).rstrip()
                fraction = _is_rendered_fraction(rendered_group)
                if fraction:
                    rendered_group = self._separate_fraction(previous, rendered_group, out)
                out.append(rendered_group)
                if fraction:
                    out.append(_after_fraction(self.text, i))
                continue
            if ch == '&':
                out.append(' ')
                i += 1
                continue
            if ch == '~':
                out.append(' ')
                i += 1
                continue
            if ch == '-':
                out.append('−')
                i += 1
                continue
            if ch in ('^', '_'):
                arg = self._argument(i + 1)
                if arg:
                    value, i = arg
                    if ch == '^' and value.strip() in {'∘', '°'}:
                        # 30^\circ is the degree sign, not a superscript ring.
                        out.append('°')
                        continue
                    trans = _SUPERSCRIPTS if ch == '^' else _SUBSCRIPTS
                    # The nested parser uses the mathematical minus sign in
                    # prose. Script glyph tables expect TeX's ASCII minus.
                    script_value = _compact_numeric_script(value)
                    translated = script_value.translate(trans)
                    fully_translated = all(
                        char.isspace() or char.translate(trans) != char
                        for char in script_value
                    )
                    if translated != script_value and fully_translated:
                        out.append(_tighten_script_operators(translated))
                    elif ch == '_':
                        out.append(f'₍{value}₎')
                    else:
                        out.append(f'^({value})')
                    continue
            out.append(ch)
            i += 1
        rendered = re.sub(r'[ \t\r\n]+', ' ', ''.join(out)).strip()
        rendered = re.sub(r'\s*([=+−×·≤≥≠≈≡])\s*', r' \1 ', rendered)
        rendered = re.sub(r'\s*([<>])\s*', r' \1 ', rendered)
        rendered = re.sub(
            r'\s*([∈∉∋∌⊂⊃⊄⊅⊆⊇⊈⊉∪∩→←↔⇒⇐⇔⟹⟸⟺↦⟶⟵⟷⇌⇆∧∨∥∦∝])\s*',
            r' \1 ', rendered,
        )
        # After a relation a minus is a sign: «x = −1», «ℰ = −L».
        rendered = re.sub(r'([=<>≤≥≠≈≡]) +− +(?=[\w(√∞])', r'\1 −', rendered)
        # A minus that opens the formula, a bracket or a list item is a sign:
        # «1, −1, −3», «(−x)».
        rendered = re.sub(r'(^|[(\[{]) *− +(?=[\w(√∞])', r'\1−', rendered)
        rendered = re.sub(r', *− +(?=[\w(√∞])', ', −', rendered)
        rendered = re.sub(r'([⟨])\s+', r'\1', rendered)
        rendered = re.sub(r'\s+([⟩])', r'\1', rendered)
        rendered = re.sub(r'([⌈⌊])\s+', r'\1', rendered)
        rendered = re.sub(r'\s+([⌉⌋])', r'\1', rendered)
        rendered = re.sub(r'₍\s+', '₍', rendered)
        rendered = re.sub(r'\s+₎', '₎', rendered)
        scripts = re.escape(_SCRIPT_CHARS)
        rendered = re.sub(r'([=+−×·≤≥≠≈≡<>])\s+(\^\{)', r'\1\2', rendered)
        # «=ᵈᵉᶠ» keeps its mark; «+ ⁴₂He» is a nuclide's prescripts, not one.
        rendered = re.sub(
            rf'([=+−×·≤≥≠≈≡<>])\s+([{scripts}]+)(?![{scripts}A-Za-zА-Яа-яЁё])', r'\1\2', rendered,
        )
        rendered = re.sub(rf'([∫∬∭∮])\s+([{scripts}]+)', r'\1\2', rendered)
        # A sum, product or limit and its limits stand apart from what they
        # apply to: «∑ᵢ₌₁ⁿ aᵢ», «∏ᵢ₌₁^((n − 1)/2) (…)», «lim₍n → ∞₎ aₙ».
        rendered = re.sub(
            rf'((?:[∑∏]|\b(?:lim|max|min|sup|inf) ?)'
            rf'(?:₍[^₎]+₎|[{scripts.replace("₍", "").replace("₎", "")}])+'
            rf'(?:\^\([^()]*(?:\([^()]*\)[^()]*)*\))?)'
            rf'(?=[A-Za-zА-Яа-яα-ωΑ-Ω0-9(√])',
            r'\1 ', rendered,
        )
        rendered = re.sub(rf'([∫∬∭∮][{scripts}]+)(?=[A-Za-zА-Яа-яα-ωΑ-Ω0-9])', r'\1 ', rendered)
        rendered = re.sub(
            rf'([∫∬∭∮][{scripts}]*₍[^₎]+₎)(?=[A-Za-zА-Яа-яα-ωΑ-Ω0-9])',
            r'\1 ', rendered,
        )
        rendered = re.sub(rf'([A-Za-zΑ-Ωα-ωℏ])\s+([{scripts}]+)', r'\1\2', rendered)
        rendered = re.sub(rf'([∂∇])\s+([{scripts}]+)', r'\1\2', rendered)
        rendered = re.sub(r'([−+])\s+(∞)', r'\1\2', rendered)
        rendered = re.sub(
            rf'([∫∬∭∮][{scripts}]*₍[^₎]+₎)(?=[∂∇√])',
            r'\1 ', rendered,
        )
        rendered = re.sub(
            rf'([∫∬∭∮][{scripts}]*₍[^₎]+₎\^\([^)]*\))(?=[A-Za-zА-Яа-яα-ωΑ-Ω0-9])',
            r'\1 ', rendered,
        )
        rendered = re.sub(r'₍\s+', '₍', rendered)
        rendered = re.sub(r'\s+₎', '₎', rendered)
        return re.sub(r' {2,}', ' ', rendered).strip()


def _replace_tex_groups(text: str, *, mark_formulas: bool = False) -> str:
    """Convert balanced TeX source groups to readable formula text."""
    if not text or '\\' not in text:
        return text
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        if text[i] == '{' and i + 1 < n and text[i + 1] == '\\':
            group = _tex_group(text, i)
            if group is None:
                # Best-effort conversion for a truncated final formula.
                out.append(_TexTextParser(text[i + 1:]).parse())
                break
            formula, i = group
            rendered = _TexTextParser(formula).parse()
            is_display_math = bool(re.match(r'\\(?:displaystyle|textstyle)\b', formula.strip()))
            has_operator = bool(
                re.search(
                    r'[=+−×·⋅*/^∫∑√<>≤≥≠≈≡∈∉∋∌⊂⊃⊄⊅⊆⊇⊈⊉∪∩∧∨⊥∥∦⊗∼≁≅≃≍≰≱≉≢∝'
                    r'→←↔⇒⇐⇔↦]',
                    rendered,
                )
                or re.search(r'\\(?:t|d)?binom\b', formula)
                or re.search(r'\\(?:over|under)brace\b', formula)
                or re.search(r'\\(?:stackrel|pmod|bmod)\b', formula)
                or re.search(r'\\operatorname(?:\*)?(?=\s|\{)', formula)
                or re.search(r'\\(?:lvert|rvert|vert|lVert|rVert|Vert)\b', formula)
                or re.search(r'\\(?:lceil|rceil|lfloor|rfloor)\b', formula)
                or re.search(r'\\begin\{(?:p|b|B|v|V)?matrix\}', formula)
                or r'\begin{cases}' in formula
            )
            if mark_formulas and is_display_math and has_operator:
                out.append(f'{FORMULA_START}{rendered}{FORMULA_END}')
            else:
                out.append(rendered)
            continue
        out.append(text[i])
        i += 1
    return ''.join(out)


def _is_unconfirmed_mathml_dump(lines: list[str]) -> bool:
    """Recognize a long vertical formula dump even when no TeX follows it."""
    items = [line.strip() for line in lines if line.strip()]
    if len(items) < 8 or any(len(item) > 48 for item in items):
        return False
    math_chars = (
        '+−-=<>(),{}.;:/_^*|·⋅×↑↓↕⇑⇓⇕→←…π∞√∂∫∑'
        + '[]\\'
        + '\u2061'
    )
    allowed = re.escape(math_chars)
    if not all(
        re.fullmatch(rf'[A-Za-z0-9Α-Ωα-ωϵϑϖϱςℏℓ{allowed} ]+', item)
        for item in items
    ):
        return False
    has_operator = any(re.search(r'[+=<>×·⋅*/^_↑↓→←]', item) for item in items)
    has_digit = any(re.search(r'\d', item) for item in items)
    return has_operator and has_digit


# ``* item`` / ``# item`` / ``: item`` from the HTML converter. A lone glyph such
# as ``*`` in a MathML dump has no text after the marker.
_LIST_ITEM_LINE_RE = re.compile(r'^[*#;:]+[ \t]+\S')


def _prose_outside_tex(line: str) -> bool:
    """Whether a line has Russian words outside its TeX formula groups."""
    pieces: list[str] = []
    pos = 0
    for match in _TEX_MATH_START_RE.finditer(line):
        if match.start() < pos:
            continue
        group = _tex_group(line, match.start())
        pieces.append(line[pos:match.start()])
        pos = group[1] if group else len(line)
    pieces.append(line[pos:])
    return bool(re.search(r'[А-Яа-яЁё]{2,}', ''.join(pieces)))


def _starts_paragraph_after(kept: list[str], line: str) -> bool:
    """A paragraph with an inline formula, after a heading or a finished sentence.

    The blank lines before it are the paragraph break of parsed HTML, not the
    padding TextExtracts put around a formula in the middle of a sentence.
    """
    if not _prose_outside_tex(line):
        return False
    previous = next((item.strip() for item in reversed(kept) if item.strip()), '')
    if not previous:
        return False
    return bool(
        _SECTION_HEADING_RE.fullmatch(previous)
        or previous.rstrip(_CLOSING_MARKS).endswith(_SENTENCE_ENDS)
        or previous.endswith(_BLOCK_CLOSERS)
        # A paragraph ending in a formula, then a capitalized sentence.
        or (
            previous.endswith('}') and _TEX_MATH_START_RE.search(previous)
            and line.lstrip()[:1].isupper()
        )
    )


def _strip_indented_math_lines(text: str) -> str:
    """Drop MathML fallback blocks immediately before their canonical TeX source.

    TextExtracts has emitted the MathML glyphs with indentation in some formats,
    and as one glyph per unindented line in others. Only remove an unindented
    block when it has several short, non-Russian lines and clear math operators;
    that keeps ordinary prose and standalone equations intact.
    """
    if not text:
        return text
    # Some TextExtracts revisions put a complete MathML fallback before the
    # canonical ``{\\displaystyle ...}`` source.  The fallback is not always
    # indented consistently enough for the streaming logic below to keep it
    # together, so remove a contiguous math-only block immediately before the
    # TeX source when that source confirms it is a duplicate display formula.
    lines = text.splitlines(keepends=True)
    remove_ranges: list[tuple[int, int]] = []
    for index, line in enumerate(lines):
        if not _TEX_MATH_START_RE.search(line):
            continue
        start = index
        nonempty: list[str] = []
        scanned_chars = 0
        cursor = index - 1
        while cursor >= 0 and scanned_chars <= 12000:
            candidate = lines[cursor]
            stripped = candidate.strip()
            # A table row or list item is structured content, not the
            # glyph-by-glyph fallback for the formula that follows it.
            if stripped.startswith('|') or _LIST_ITEM_LINE_RE.match(stripped):
                break
            math_chars = '+−-=<>[]{}.,;:/\\_^*|·⋅×↑↓↕⇑⇓⇕→←…π∞√'
            if stripped and (
                len(stripped) > 48
                or any(
                    not (char.isalnum() or char.isspace() or char in math_chars)
                    for char in stripped
                )
            ):
                break
            scanned_chars += len(candidate)
            if stripped:
                nonempty.append(stripped)
            start = cursor
            cursor -= 1
        fallback = '\n'.join(nonempty)
        has_operator = bool(re.search(r'[+=<>×·⋅*/^_↑↓→←]', fallback))
        has_digit = bool(re.search(r'\d', fallback))
        if len(nonempty) >= 8 and has_operator and has_digit:
            remove_ranges.append((start, index))
    if remove_ranges:
        removed: set[int] = set()
        for start, end in remove_ranges:
            removed.update(range(start, end))
        text = ''.join(line for index, line in enumerate(lines) if index not in removed)

    kept: list[str] = []
    pending: list[str] = []
    for line in text.splitlines(keepends=True):
        if line.lstrip().startswith('|') or _LIST_ITEM_LINE_RE.match(line.lstrip()):
            kept.extend(pending)
            pending.clear()
            kept.append(line)
            continue
        indented = line.startswith((' ', '\t'))
        has_tex = bool(_TEX_MATH_START_RE.search(line))
        if has_tex:
            # TextExtracts emits a vertical MathML text fallback before its
            # canonical TeX source. The TeX form is enough to render it once.
            unindented = [
                item.strip() for item in pending
                if item.strip() and not item.startswith((' ', '\t'))
            ]
            has_operator = any(re.search(r'[+=<>×·*/^_↑↓↕⇑⇓⇕→←]', item) for item in unindented)
            has_digit = any(re.search(r'\d', item) for item in unindented)
            is_vertical_dump = (
                len(unindented) >= 3
                and has_operator
                and has_digit
            )
            if not unindented and pending and _starts_paragraph_after(kept, line):
                kept.extend(pending)
                pending.clear()
            elif not unindented or is_vertical_dump:
                pending.clear()
            else:
                kept.extend(pending)
                pending.clear()
            kept.append(line)
        elif indented and not re.search(r'[А-Яа-яЁё]{2,}', line):
            pending.append(line)
        elif (
            len(line.strip()) <= 48
            and (
                not re.search(r'[А-Яа-яЁё]{2,}', line)
                or re.fullmatch(
                    r'\s*(?:[A-Za-z0-9]+)?\s*\([А-Яа-яЁё]{2,}\.?\)\s*',
                    line,
                )
            )
            and re.fullmatch(
                r'[A-Za-zА-Яа-яЁё0-9０-９+−=<>()[\]{}.,;:/\\_^*|·×↑↓↕⇑⇓⇕→←\s]*',
                line,
            )
        ):
            # Unindented MathML fallback glyphs (for example A / g / + / 2 / H
            # / N / O / 3 / (конц.)) are ambiguous line by line. Buffer them
            # and discard only when the following TeX confirms a numeric formula.
            pending.append(line)
        elif not line.strip():
            pending.append(line)
        else:
            if not _is_unconfirmed_mathml_dump(pending):
                kept.extend(pending)
            pending.clear()
            kept.append(line)
    # Keep short/ambiguous candidates; drop only a strong MathML dump even at EOF.
    if not _is_unconfirmed_mathml_dump(pending):
        kept.extend(pending)
    return ''.join(kept)


_SENTENCE_ENDS = ('.', '!', '?', '…', ':')
_CLOSING_MARKS = '»"”)]'
_BLOCK_CLOSERS = (QUOTE_END, TABLE_END, DETAILS_SUMMARY_END, DETAILS_END, CODE_END, DISPLAY_END)
_CODE_BLOCK_RE = re.compile(
    re.escape(CODE_START) + r'.*?(?:' + re.escape(CODE_END) + r'|$)', re.DOTALL,
)


def _collapse_extract_whitespace(text: str) -> str:
    """Normalize blanks after math/image cleanup so prose reads as paragraphs."""
    if not text:
        return text

    # The extract API represents hatnotes / disambiguation notices as a short
    # first paragraph. Keep its separation from the actual article lead while
    # continuing to repair line breaks elsewhere in the extract.
    lead_note_boundary = None
    lead_match = re.match(r'^([^\n]+)\n{2,}', text)
    if lead_match and _LEAD_NOTE_RE.match(lead_match.group(1).strip()):
        lead_note_boundary = '\u0000CENSORLY_LEAD_NOTE_BOUNDARY\u0000'
        text = lead_match.group(1) + lead_note_boundary + text[lead_match.end():]

    def collapse_prose_linebreak(match: re.Match[str]) -> str:
        # Keep a wiki heading on its own line so _headings_to_marked can find it.
        preceding_lines = (match.string[:match.start()] + match.group(1)).split('\n')
        previous_line = preceding_lines[-1]
        if _SECTION_HEADING_RE.fullmatch(previous_line.strip()):
            return match.group(0)
        # A finished sentence before a capitalized one is a paragraph break,
        # not the two halves of a sentence around a removed formula.
        if (
            '\n\n' in match.group(0)
            and previous_line.rstrip().rstrip(_CLOSING_MARKS).endswith(_SENTENCE_ENDS)
            and match.group(2).isupper()
        ):
            return match.group(0)
        # The same for a paragraph that ends without a full stop: «(К. Харвуд,
        # 1992)», a caption, a quoted reply, a formula. Only a comma, colon or
        # dash leaves a sentence open across the break.
        if (
            '\n\n' in match.group(0)
            and match.group(2).isupper()
            and (
                previous_line.rstrip()[-1:].isalnum()
                or previous_line.rstrip().endswith((')', '»', '"', FORMULA_END))
            )
        ):
            return match.group(0)
        # A quotation is its own block, and its stanzas stay apart inside it.
        # So are a table, a collapsed block (and its title) and a listing.
        if previous_line.endswith(_BLOCK_CLOSERS) or (
            match.string.rfind(QUOTE_START, 0, match.start())
            > match.string.rfind(QUOTE_END, 0, match.start())
        ):
            return match.group(0)
        next_line = match.group(2)
        previous_is_wrapped_list_text = (
            len(preceding_lines) >= 2
            and bool(re.match(r'^[ \t]*[*#]+[ \t]*', preceding_lines[-2]))
            and bool(previous_line.strip())
        )
        # TextExtracts represents wiki list items as separate lines (usually
        # ``* item`` / ``# item``). Preserve those line breaks; ordinary prose
        # wraps still join into a continuous paragraph below.
        if (
            re.match(r'^[ \t]*[*#;:]', next_line)
            or re.match(r'^[ \t]*[*#;:]', previous_line)
            or re.match(r'^[ \t]*\| ', next_line)
            or re.match(r'^[ \t]*\| ', previous_line)
            or previous_is_wrapped_list_text
        ):
            return match.group(0)
        return f'{match.group(1)} {match.group(2)}'

    text = text.replace('\u2061', '')  # function-application (MathML)
    text = re.sub(r'[ \t]+\n', '\n', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    # Punctuation that followed a removed display formula or a footnote on
    # its own source line; a "; " or ": " line is a definition list term or
    # description.
    # After a display formula it ends the formula's own line.
    text = re.sub(
        re.escape(DISPLAY_END) + r'[ \t]*\n*[ \t]*([,.!?…]|[;:](?![ \t]))',
        lambda match: match.group(1) + DISPLAY_END, text,
    )
    text = re.sub(re.escape(DISPLAY_END) + r'(\n+)[ \t]+', DISPLAY_END + r'\1', text)
    text = re.sub(r'\n+[ \t]*([,.!?…]|[;:](?![ \t]))', r'\1', text)
    # "в 1924 г.." and "года.." (a footnote between the dots): one full stop.
    # "!..", "?..", an ellipsis and a range "−25..−30" stay.
    text = re.sub(r'(?<![.!?…])\.\.(?![.\d+−-])', '.', text)
    # Mid-sentence leftovers: "скорость\n\nсоответствует" / "скорость\n соответствует".
    text = re.sub(r'([^\n])\n{2,}[ \t]*([^\W\d_])', collapse_prose_linebreak, text)
    text = re.sub(r'([^\n])\n[ \t]*([^\W\d_])', collapse_prose_linebreak, text)
    # A run of formula-terminating semicolons, not a single prose semicolon.
    text = re.sub(r';{2,}', '', text)
    text = re.sub(r';\s*([.,])', r'\1', text)
    text = re.sub(r'[ \t]{2,}', ' ', text)
    text = re.sub(r'\(\s+', '(', text)
    text = re.sub(r'\s+\)', ')', text)
    text = _EMPTY_PAREN_RE.sub('', text)
    text = text.replace(lead_note_boundary or '\u0000CENSORLY_UNUSED_BOUNDARY\u0000', '\n\n')
    return text.strip()


def _strip_ipa_brackets(text: str) -> str:
    """Drop […] groups that contain phonetic signs. Keep [100]/[010]/[001]."""
    def repl(match: re.Match[str]) -> str:
        group = match.group(0)
        if re.search(r'\\[A-Za-z]+|[=+−×*/^_∫∑∂∇≤≥]', group):
            return group  # Square-bracketed formula or vector notation.
        if _IPA_CHAR_RE.search(group):
            return ''
        return group

    return _SQUARE_BRACKET_RE.sub(repl, text)


def _tidy_pronunciation_gaps(text: str) -> str:
    """Close holes left where a pronunciation dump used to sit."""
    text = re.sub(r'\([ \t\u00a0]+', '(', text)
    text = re.sub(r'[ \t\u00a0]+\)', ')', text)
    text = _EMPTY_PAREN_RE.sub('', text)
    # «Shakespeare, ; 26» after the pronunciation between the separators is
    # gone; «San José, [..], [..]; исп.» leaves a run of them.
    merged = None
    while merged != text:
        merged, text = text, re.sub(r'([,;])[ \t\u00a0]*([,;])', r'\2', text)
    text = re.sub(r'[ \t\u00a0]+([,.;:!?…])', r'\1', text)
    text = re.sub(r'[ \t\u00a0]{2,}', ' ', text)
    # «Apple Inc (, «Эппл»)», «Berlin (нем. Berlin,)», «местн. [..], [..])»:
    # the transcriptions and audio sit in the lead's parentheses. Further
    # down «(,» and «,)» can be text: a smiley «;)», a matrix column A(,j),
    # «левая скобка (,».
    lead, sep, rest = text.partition('\n\n')
    lead = _DANGLING_LABEL_RE.sub('', lead)
    lead = re.sub(r'([,;])[ \t\u00a0]*([,;])', r'\2', lead)
    lead = re.sub(r'\([ \t\u00a0]*[,;][ \t\u00a0]*', '(', lead)
    lead = re.sub(r'[ \t\u00a0]*[,;][ \t\u00a0]*\)', ')', lead)
    text = lead + sep + rest
    text = _EMPTY_PAREN_RE.sub('', text)
    return text


def _strip_pronunciations(text: str) -> str:
    """Drop ruwiki lead transcriptions that explaintext flattens out of .IPA."""
    if not text:
        return text
    text = _PRONUNCIATION_LABEL_RE.sub('', text)
    text = _strip_ipa_brackets(text)
    lead, sep, rest = text.partition('\n\n')
    lead = _IPA_SLASHES_RE.sub(lambda match: '' if _IPA_CHAR_RE.search(match.group(0)) else match.group(0), lead)
    return _tidy_pronunciation_gaps(lead + sep + rest)


def _strip_bracket_notes(text: str) -> str:
    """Drop citation footnotes and editorial [уточнить]-style notes; keep [100]/Miller."""
    if not text:
        return text
    text = _strip_pronunciations(text)
    if '[' not in text:
        return text
    text = _NUMERIC_FOOTNOTE_RE.sub('', text)
    text = _EDITORIAL_BRACKET_RE.sub('', text)
    # "слово  ." / "слово ," after note removal
    text = re.sub(r' +([,.;:!?…])', r'\1', text)
    text = re.sub(r' {2,}', ' ', text)
    return text


def _format_wiki_lists(text: str) -> str:
    """Render plaintext wiki list markers as readable article text."""
    lines = text.split('\n')
    output: list[str] = []
    output_is_compact_row: list[bool] = []
    ordered_counters: dict[int, int] = {}
    definition_term = ''
    last_list_item = False

    for line in lines:
        # A list can open a quotation.
        match = re.match(rf'^({QUOTE_START}?[ \t]*)([*#]+)[ \t]*(.*)$', line)
        if match:
            indent, markers, item = match.groups()
            # Keep damaged/deeply nested source from producing huge indentation.
            depth = min(len(markers), 6)
            marker = markers[-1]
            # A change in list kind/depth starts a new numbering sequence.
            if marker == '#':
                ordered_counters = {
                    level: count for level, count in ordered_counters.items()
                    if level <= depth
                }
                ordered_counters[depth] = ordered_counters.get(depth, 0) + 1
                prefix = f'{ordered_counters[depth]}. '
            else:
                ordered_counters = {
                    level: count for level, count in ordered_counters.items()
                    if level < depth
                }
                ordered_counters.pop(depth, None)
                prefix = '• '
            output.append(f'{indent}{"  " * (depth - 1)}{prefix}{item}')
            output_is_compact_row.append(True)
            definition_term = ''
            last_list_item = True
            continue

        definition = re.match(r'^[ \t]*([;:])[ \t]*(.*)$', line)
        if definition:
            marker, value = definition.groups()
            if marker == ';':
                definition_term = value
                output.append(value)
                output_is_compact_row.append(True)
            elif definition_term:
                output[-1] = f'{output[-1]} — {value}'
                definition_term = ''
            else:
                output.append(f'  {value}')
                output_is_compact_row.append(True)
            ordered_counters.clear()
            last_list_item = False
            continue

        table_row = re.match(r'^[ \t]*\|[ \t]*(.*)$', line)
        if table_row:
            output.append(table_row.group(1))
            output_is_compact_row.append(True)
            ordered_counters.clear()
            definition_term = ''
            last_list_item = False
            continue

        # TextExtracts sometimes wraps one list item onto an unmarked line.
        # A lowercase continuation is a useful signal; capitalized prose after
        # the list remains a separate paragraph (as in the «Корень» extract).
        stripped = line.strip()
        if (
            last_list_item
            and stripped
            and stripped[0].islower()
            and output
        ):
            output[-1] = f'{output[-1]} {stripped}'
            continue
        output.append(line)
        output_is_compact_row.append(False)
        ordered_counters.clear()
        definition_term = ''
        last_list_item = False

    rendered: list[str] = []
    for index, line in enumerate(output):
        rendered.append(line)
        if index + 1 < len(output):
            if output_is_compact_row[index] and output_is_compact_row[index + 1]:
                rendered.append('\u2028')
            else:
                rendered.append('\n')
    return ''.join(rendered)


def clean_wiki_extract(extract: str, *, mark_formulas: bool = False) -> str:
    """Convert TextExtracts math dumps to readable, tokenizable raw text."""
    text = extract or ''
    # A code listing is shown as is: its brackets, parentheses and indentation
    # are not footnotes or blanks to tidy.
    listings = _CODE_BLOCK_RE.findall(text)
    text = _CODE_BLOCK_RE.sub(CODE_START + CODE_END, text)
    text = _strip_indented_math_lines(text)
    text = _replace_tex_groups(text, mark_formulas=mark_formulas)
    text = _strip_bracket_notes(text)
    text = _collapse_extract_whitespace(text)
    text = _format_wiki_lists(text).strip('\n')
    restored = iter(listings)
    return re.sub(re.escape(CODE_START + CODE_END), lambda _match: next(restored, ''), text)


def _headings_to_marked(extract: str) -> str:
    """Wrap == Heading == as marked spans for larger play UI (tokenize in_heading)."""
    from games.puzzles.censorly.text.tokenize import HEADING_END, HEADING_LEVEL_SEP, HEADING_START

    def repl(match: re.Match[str]) -> str:
        name = (match.group(2) or '').strip()
        if not name:
            return ''
        # == is a section (2), === a subsection (3), and so on, same as HTML h2–h6.
        level = min(6, max(2, len(match.group(1) or '==')))
        return f'{HEADING_START}{level}{HEADING_LEVEL_SEP}{name}{HEADING_END}'

    # The prefix form also repairs older saved extracts where whitespace
    # cleanup joined the text after a heading onto the same line.
    return _SECTION_HEADING_PREFIX_RE.sub(repl, extract or '')


def _trim_extract(extract: str, *, mark_formulas: bool = False) -> tuple[str, bool]:
    """Return (text, truncated). Prefer cutting before a section heading."""
    text = clean_wiki_extract(extract or '', mark_formulas=mark_formulas)
    text = _strip_tail_sections(text)
    text = _strip_empty_sections(text)
    if len(text) <= MAX_BODY_CHARS:
        return _headings_to_marked(text), False

    cut = text[:MAX_BODY_CHARS]
    # Prefer ending just before the last full section heading in the window.
    best = -1
    for match in _SECTION_HEADING_RE.finditer(cut):
        if match.start() >= MIN_BODY_CHARS:
            best = match.start()
    if best >= MIN_BODY_CHARS:
        trimmed = cut[:best].rstrip()
    else:
        trimmed = cut
        for sep in ('\n\n', '\n', '. '):
            idx = trimmed.rfind(sep)
            if idx >= MIN_BODY_CHARS:
                trimmed = trimmed[: idx + len(sep)].rstrip()
                break
        else:
            trimmed = trimmed.rstrip()
    # A collapsed block cut off right after its title would open on nothing.
    trimmed = re.sub(
        re.escape(DETAILS_START) + r'[^' + re.escape(DETAILS_END) + r']*?'
        + re.escape(DETAILS_SUMMARY_END) + r'\s*$',
        '', trimmed,
    ).rstrip()
    trimmed = _strip_empty_sections(trimmed)
    return _headings_to_marked(trimmed), True


def fetch_article(
    title: str,
    *,
    session: Optional[requests.Session] = None,
    timeout: int = 30,
    revid: int | None = None,
    html_cache_dir: Path | None = None,
) -> WikiArticle:
    """Load the article text for a Russian Wikipedia title.

    With ``revid`` the text of that revision is parsed instead of the current
    one: re-parsing a saved puzzle keeps the article its players saw. A
    revision never changes, so offline tools pass ``html_cache_dir`` to keep
    its API response on disk and re-parse without Wikipedia.
    """
    title = title_from_user_input(title)
    sess = session or requests.Session()
    params = {
        # Full parser HTML, not prop=extracts: TextExtracts removes every div
        # on Wikipedia's side, and with them the {{Цитата}} quotations.
        'action': 'parse',
        'format': 'json',
        'formatversion': 2,
        'prop': 'text|revid|properties',
        'disableeditsection': 1,
        'disablelimitreport': 1,
        'redirects': 1,
        'page': title,
    }
    if revid:
        del params['redirects'], params['page']
        params['oldid'] = int(revid)
    cache_path = Path(html_cache_dir) / f'{int(revid)}.json.gz' if revid and html_cache_dir else None
    if cache_path is not None and cache_path.exists():
        data = json.loads(gzip.decompress(cache_path.read_bytes()))
    else:
        try:
            resp = sess.get(
                WIKI_API,
                params=params,
                headers={'User-Agent': USER_AGENT},
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException as exc:
            raise WikipediaRequestFailed(f'Не удалось загрузить статью: {exc}') from exc
        except ValueError as exc:
            raise WikipediaRequestFailed('Некорректный ответ Wikipedia API') from exc
        if cache_path is not None and isinstance(data, dict) and isinstance(data.get('parse'), dict):
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(gzip.compress(json.dumps(data, ensure_ascii=False).encode('utf-8')))

    if not isinstance(data, dict):
        raise WikipediaRequestFailed('Некорректный ответ Wikipedia API')
    error = data.get('error')
    if isinstance(error, dict):
        if error.get('code') in {'missingtitle', 'invalidtitle', 'nosuchrevid'}:
            raise CensorlyArticleRejected('Статья не найдена')
        raise WikipediaRequestFailed(f'Wikipedia API вернул ошибку: {error.get("code") or error}')
    page = data.get('parse')
    if not isinstance(page, dict):
        raise WikipediaRequestFailed('Wikipedia API вернул ответ без статьи')
    try:
        pageid = int(page.get('pageid') or 0)
    except (TypeError, ValueError) as exc:
        raise WikipediaRequestFailed('Некорректный идентификатор страницы в ответе Wikipedia API') from exc
    if pageid <= 0:
        raise CensorlyArticleRejected('Статья не найдена')
    extract = _html_extract_to_text(page.get('text') or '')
    resolved_title = (page.get('title') or title).strip()
    properties = page.get('properties') or {}
    if 'disambiguation' in properties:
        raise CensorlyArticleRejected('Это страница неоднозначности')
    if _looks_like_disambiguation(extract):
        raise CensorlyArticleRejected('Похоже на страницу неоднозначности')
    if len(extract) < MIN_BODY_CHARS:
        raise CensorlyArticleRejected('Статья слишком короткая')
    extract, truncated = _trim_extract(extract, mark_formulas=True)
    if len(extract) < MIN_BODY_CHARS:
        raise CensorlyArticleRejected('Статья слишком короткая после очистки')
    revid_raw = page.get('revid')
    try:
        revid = int(revid_raw) if revid_raw else None
    except (TypeError, ValueError):
        revid = None
    return WikiArticle(
        title=resolved_title,
        pageid=pageid,
        extract=extract,
        truncated=truncated,
        revid=revid,
    )


def article_redirect_titles(title: str) -> list[str]:
    """Titles redirecting to the article, its names before a rename among them.

    Best effort: the caller only looks for duplicates, so a Wikipedia failure
    must not fail the player's submission.
    """
    try:
        response = requests.get(
            WIKI_API,
            params={
                'action': 'query', 'format': 'json', 'prop': 'redirects',
                'titles': title, 'rdnamespace': 0, 'rdlimit': 'max', 'rdprop': 'title',
            },
            headers={'User-Agent': USER_AGENT},
            timeout=5,
        )
        response.raise_for_status()
        pages = response.json()['query']['pages']
        return [row['title'] for page in pages.values() for row in page.get('redirects', ())]
    except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning('event=censorly_redirects_failed title=%r detail=%s', title, exc)
        return []


def suggest_article_titles(prefix: str, *, limit: int = 8, session: Optional[requests.Session] = None) -> list[str]:
    """Return Russian Wikipedia prefix matches for a typeahead control."""
    query = (prefix or '').strip()
    if len(query) < 2:
        return []
    cache_input = f'{query.casefold()}:{min(max(int(limit), 1), 10)}'
    cache_key = 'censorly_wiki_prefix_v1:' + hashlib.sha256(cache_input.encode('utf-8')).hexdigest()
    suggestion_cache = caches['censorly_api']
    cached = suggestion_cache.get(cache_key)
    if cached is not None:
        return cached
    sess = session or requests.Session()
    try:
        response = sess.get(
            WIKI_API,
            params={
                'action': 'query', 'format': 'json', 'list': 'prefixsearch',
                'pssearch': query, 'psnamespace': 0, 'pslimit': min(max(int(limit), 1), 10),
            },
            headers={'User-Agent': USER_AGENT},
            timeout=5,
        )
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as exc:
        raise WikiFetchError('Не удалось получить подсказки Wikipedia') from exc
    if not isinstance(data, dict):
        raise WikiFetchError('Не удалось получить подсказки Wikipedia')
    query_data = data.get('query')
    if not isinstance(query_data, dict):
        return []
    matches = query_data.get('prefixsearch')
    if not isinstance(matches, list):
        return []
    titles = [
        str(row.get('title') or '').strip()
        for row in matches
        if isinstance(row, dict) and str(row.get('title') or '').strip()
    ]
    suggestion_cache.set(cache_key, titles, timeout=15 * 60)
    return titles
