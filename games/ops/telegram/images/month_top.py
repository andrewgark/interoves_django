"""Cards for the monthly «best players» channel post.

One PNG per daily game: the month's top players of its results table, drawn
from a self-contained HTML page in headless Chromium, so the cards look the
same on a laptop and on Green (fonts are embedded, not looked up).
"""

from __future__ import annotations

import base64
import html
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from django.conf import settings

_FONT_DIR = Path(settings.BASE_DIR) / 'static' / 'fonts' / 'noto-sans-mono'
_FONT_SUBSETS = (
    ('noto-sans-mono-cyrillic-ext.woff2',
     'U+0460-052F, U+1C80-1C8A, U+20B4, U+2DE0-2DFF, U+A640-A69F, U+FE2E-FE2F'),
    ('noto-sans-mono-cyrillic.woff2', 'U+0301, U+0400-045F, U+0490-0491, U+04B0-04B1, U+2116'),
    ('noto-sans-mono-latin-ext.woff2',
     'U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, '
     'U+0329, U+1D00-1DBF, U+1E00-1E9F, U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C0, '
     'U+2113, U+2C60-2C7F, U+A720-A7FF'),
    ('noto-sans-mono-latin.woff2',
     'U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, '
     'U+0308, U+0329, U+2000-206F, U+20AC, U+2122, U+2191, U+2193, U+2212, U+2215, '
     'U+FEFF, U+FFFD'),
)
_EMOJI_FONT_URL = 'https://interoves.local/telegram-shot/NotoColorEmoji.ttf'

CARD_WIDTH = 1080


@dataclass(frozen=True)
class TopRow:
    name: str
    is_anon: bool
    time_display: str
    attempts_display: str = ''
    # Shared by rows that show the same figure.
    rank: int = 0


@dataclass(frozen=True)
class TopList:
    heading: str
    rows: tuple[TopRow, ...]
    # Which figure is the ranking key: 'time' or 'attempts'.
    metric: str = 'time'


@dataclass(frozen=True)
class GameCard:
    game_title: str
    month_label: str          # «ноябрь 2026»
    accent: str               # CSS colour of the game
    perfect_count: int        # players who solved every release
    release_count: int        # releases in the month
    # Accusative forms after «решили все N»: лесенку / лесенки / лесенок.
    release_forms: tuple[str, str, str]
    player_count: int         # everyone with a row in the month table
    lists: tuple[TopList, ...] = field(default_factory=tuple)
    footer_url: str = ''


def _ru_plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if 11 <= n % 100 <= 14:
        return many
    if n % 10 == 1:
        return one
    if 2 <= n % 10 <= 4:
        return few
    return many


@lru_cache(maxsize=1)
def _font_face_css() -> str:
    faces = []
    for filename, unicode_range in _FONT_SUBSETS:
        data = base64.b64encode((_FONT_DIR / filename).read_bytes()).decode()
        faces.append(
            '@font-face{font-family:"CardMono";font-weight:400 700;'
            'src:url(data:font/woff2;base64,%s) format("woff2");unicode-range:%s;}'
            % (data, unicode_range)
        )
    faces.append(
        '@font-face{font-family:"CardEmoji";src:url("%s") format("truetype");}' % _EMOJI_FONT_URL
    )
    return ''.join(faces)


_CSS = '''
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { background: #f5f7f6; }
body {
  width: %(width)dpx;
  font-family: "CardMono", "CardEmoji", monospace;
  color: #1a1a1a;
  padding: 44px;
}
.card {
  background: #fff;
  border-radius: 28px;
  border: 2px solid #d0d5d2;
  overflow: hidden;
}
.head {
  background: var(--accent);
  color: #fff;
  padding: 34px 44px 30px;
}
.kicker {
  font-size: 22px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  opacity: 0.85;
}
.title {
  font-size: 64px;
  font-weight: 700;
  line-height: 1.05;
  margin-top: 10px;
}
.sub {
  font-size: 23px;
  line-height: 1.4;
  margin-top: 16px;
  opacity: 0.95;
}
.sub b { font-weight: 700; }
.lists { display: flex; gap: 0; }
.list { flex: 1 1 0; min-width: 0; padding: 26px 34px 18px; }
.list + .list { border-left: 2px solid #e6ebe8; }
.list h2 {
  font-size: 21px;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--accent);
  margin: 0 0 12px 6px;
}
.row {
  display: flex;
  align-items: center;
  gap: 16px;
  height: 58px;
  padding: 0 6px;
  border-bottom: 1px solid #eef1ef;
}
.row:last-child { border-bottom: 0; }
.rank {
  flex: 0 0 44px;
  height: 44px;
  border-radius: 50%%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 22px;
  font-weight: 700;
  color: #5c6560;
}
.rank.r1 { background: #f2c94c; color: #3d2f00; }
.rank.r2 { background: #d5dade; color: #2b3135; }
.rank.r3 { background: #e0a370; color: #3d1f05; }
.name {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 26px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.name.anon { color: #5c6560; }
.top3 .name { font-weight: 700; }
.val {
  flex: 0 0 auto;
  font-size: 26px;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}
.val small {
  display: block;
  margin-top: -2px;
  font-size: 15px;
  font-weight: 400;
  color: #5c6560;
  text-align: right;
}
.lists.two .name, .lists.two .val { font-size: 23px; }
.lists.two .list { padding: 26px 26px 18px; }
.lists.two .row { gap: 12px; }
.foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 18px 44px 22px;
  background: #f5f7f6;
  border-top: 2px solid #e6ebe8;
  font-size: 20px;
  color: #5c6560;
}
.foot b { color: #1a1a1a; }
'''


def _value_html(row: TopRow, metric: str) -> str:
    if metric == 'attempts':
        main, note = row.attempts_display, row.time_display
    else:
        # Solved everything, but no timer: the site shows a dash too.
        main, note = row.time_display or '—', ''
    note_html = '<small>{}</small>'.format(html.escape(note)) if note else ''
    return '<div class="val">{}{}</div>'.format(html.escape(main), note_html)


def _list_html(top: TopList) -> str:
    rows = []
    for index, row in enumerate(top.rows, start=1):
        rank = row.rank or index
        rank_cls = 'rank r{}'.format(rank) if rank <= 3 else 'rank'
        rows.append(
            '<div class="row{top}"><div class="{rank_cls}">{n}</div>'
            '<div class="name{anon}">{name}</div>{value}</div>'.format(
                top=' top3' if rank <= 3 else '',
                rank_cls=rank_cls,
                n=rank,
                anon=' anon' if row.is_anon else '',
                name=html.escape(row.name),
                value=_value_html(row, top.metric),
            )
        )
    return '<div class="list"><h2>{}</h2>{}</div>'.format(
        html.escape(top.heading), ''.join(rows),
    )


def card_html(card: GameCard) -> str:
    lists_cls = 'lists two' if len(card.lists) > 1 else 'lists'
    measure = ('Средние попытки и время на одну задачу.' if len(card.lists) > 1
               else 'Среднее время на одну задачу.')
    sub = (
        'Решили все {releases} {word}: <b>{perfect}</b> из {players} {players_word}.<br>{measure}'
    ).format(
        measure=measure,
        releases=card.release_count,
        word=html.escape(_ru_plural(card.release_count, *card.release_forms)),
        players_word=_ru_plural(card.player_count, 'игрока', 'игроков', 'игроков'),
        perfect=card.perfect_count,
        players=card.player_count,
    )
    return (
        '<!doctype html><html><head><meta charset="utf-8"><style>{fonts}{css}</style></head>'
        '<body><div class="card" style="--accent:{accent}">'
        '<div class="head"><div class="kicker">Inter Oves, {month}</div>'
        '<div class="title">{title}</div><div class="sub">{sub}</div></div>'
        '<div class="{lists_cls}">{lists}</div>'
        '<div class="foot"><span>Лучшие игроки месяца</span><b>{url}</b></div>'
        '</div></body></html>'
    ).format(
        fonts=_font_face_css(),
        css=_CSS % {'width': CARD_WIDTH},
        accent=card.accent,
        month=html.escape(card.month_label),
        title=html.escape(card.game_title),
        sub=sub,
        lists_cls=lists_cls,
        lists=''.join(_list_html(top) for top in card.lists),
        url=html.escape(card.footer_url),
    )


def render_cards_png(cards: list[GameCard]) -> list[bytes]:
    """Render every card in one browser session; PNGs in the same order."""
    from playwright.sync_api import sync_playwright

    from games.ops.telegram.images.ladder import (
        _ensure_playwright_browsers_path,
        _find_emoji_font,
        _install_emoji_font_route,
    )

    _ensure_playwright_browsers_path()
    emoji_font = _find_emoji_font()
    out = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, timeout=30000)
        try:
            page = browser.new_page(
                viewport={'width': CARD_WIDTH, 'height': 800},
                device_scale_factor=1,
            )
            if emoji_font:
                _install_emoji_font_route(page, emoji_font)
            for card in cards:
                page.set_content(card_html(card), wait_until='load')
                page.evaluate('async () => { await document.fonts.ready; }')
                out.append(page.locator('body').screenshot(type='png'))
        finally:
            browser.close()
    return out
