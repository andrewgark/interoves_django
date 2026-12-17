"""Static outbound links for main and project-scoped hub pages.

Telegram chat invites are ``members_only``: anonymous visitors (and the bots
scraping the hub) do not see them; signed-in players do.
"""

import re

from django.utils.safestring import SafeData, mark_safe

MAIN_DESYATOCHKI_PARTICIPANTS_CHAT_URL = 'https://t.me/+-OYo2CDi7RdkZjNi'

MAIN_COMMUNITY_LINKS = [
    {'kind': 'telegram', 'title': 'Телеграм-канал', 'href': 'https://t.me/interoves'},
    {'kind': 'twitter', 'title': 'X (Twitter)', 'href': 'https://x.com/interoves'},
    {'kind': 'instagram', 'title': 'Instagram', 'href': 'https://www.instagram.com/interoveslocumpraesta/'},
    {'kind': 'telegram', 'title': 'Чат участников', 'href': MAIN_DESYATOCHKI_PARTICIPANTS_CHAT_URL, 'members_only': True},
    {
        'kind': 'telegram',
        'title': 'Чат решающих PuzzleHunts',
        'href': 'https://t.me/+vvNjCE3UY9A3NWUy',
        'members_only': True,
    },
    {'kind': 'telegram', 'title': 'Разработчик: Андрей', 'href': 'https://t.me/andrewgark'},
]

MAIN_INTERESTING_LINKS = [
    {
        'kind': 'nutrimatic',
        'title': 'Nutrimatic',
        'note': 'поиск слов по маске',
        'href': '/nutrimatic-ru/',
    },
    {
        'kind': 'eurovision',
        'title': 'Буклеты к Евровидению',
        'note': 'красивые',
        'href': '/eurovision_booklet/',
    },
    {'kind': 'vpn', 'title': 'VPN от наших друзей', 'href': '/vpn/'},
]

GLOWBYTE_PARTICIPANTS_CHAT_URL = 'https://t.me/joinchat/RUpU9KKhgLI4NDQy'

GLOWBYTE_COMMUNITY_LINKS = [
    {'kind': 'telegram', 'title': 'Чат участников', 'href': GLOWBYTE_PARTICIPANTS_CHAT_URL, 'members_only': True},
]


def visible_community_links(links: list, user) -> list:
    """Drop members-only links (chat invites) for anonymous visitors."""
    if getattr(user, 'is_authenticated', False):
        return list(links)
    return [link for link in links if not link.get('members_only')]


def members_chat_url(url: str, user):
    """Chat invite URL for signed-in users, ``None`` for anonymous visitors."""
    return url if getattr(user, 'is_authenticated', False) else None


_MEMBERS_ONLY_RE = re.compile(r'<!--\s*members-only\s*-->(.*?)<!--\s*/members-only\s*-->', re.S)


_PAL_KICKER_RE = re.compile(r'<p class="pal-kicker">\s*(.*?)\s*</p>', re.S)
_FOLLOWING_H2_RE = re.compile(r'\s*<h2\b([^>]*)>(.*?)</h2>', re.S)


def inline_rules_kicker(html):
    """Move a rules eyebrow into the heading row.

    A kicker directly above an ``h2`` becomes a filled cell in that heading.
    A kicker with no heading under it is the title itself, so it becomes the
    ``h2``. Stored rules HTML (HTMLPage) still uses the old eyebrow; folding
    it here keeps the admin text and drops the line above the title.
    """
    if not html or 'pal-kicker' not in str(html):
        return html
    raw = str(html)
    parts = []
    cursor = 0
    for match in _PAL_KICKER_RE.finditer(raw):
        parts.append(raw[cursor:match.start()])
        label = match.group(1)
        following = _FOLLOWING_H2_RE.match(raw[match.end():])
        if following:
            attrs = following.group(1)
            if 'class="' in attrs:
                attrs = attrs.replace('class="', 'class="new-cell-row ', 1)
            else:
                attrs += ' class="pal-title new-cell-row"'
            title = following.group(2)
            parts.append(
                '<h2{}><span class="new-cell">{}</span>'
                '<span class="new-cell-row__text">{}</span></h2>'.format(attrs, label, title)
            )
            cursor = match.end() + following.end()
        else:
            parts.append('<h2 class="pal-title">{}</h2>'.format(label))
            cursor = match.end()
    parts.append(raw[cursor:])
    folded = ''.join(parts)
    return mark_safe(folded) if isinstance(html, SafeData) else folded


def members_only_html(html, user):
    """Rules HTML from the admin with ``<!--members-only-->…<!--/members-only-->``
    blocks (chat invites) kept for signed-in users and cut for everyone else,
    so the invite never reaches anonymous visitors or scrapers."""
    html = inline_rules_kicker(html)
    if not html or '-->' not in str(html):
        return html
    keep = getattr(user, 'is_authenticated', False)
    result = _MEMBERS_ONLY_RE.sub(lambda m: m.group(1) if keep else '', str(html))
    return mark_safe(result) if isinstance(html, SafeData) else result


def project_hub_community_links(project_id: str, user) -> list:
    if project_id == 'glowbyte':
        return visible_community_links(GLOWBYTE_COMMUNITY_LINKS, user)
    return []


def project_desyatochki_rules_chat_url(project_id: str, user):
    if project_id == 'glowbyte':
        return members_chat_url(GLOWBYTE_PARTICIPANTS_CHAT_URL, user)
    return members_chat_url(MAIN_DESYATOCHKI_PARTICIPANTS_CHAT_URL, user)
