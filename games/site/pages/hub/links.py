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


def members_only_html(html, user):
    """Rules HTML from the admin with ``<!--members-only-->…<!--/members-only-->``
    blocks (chat invites) kept for signed-in users and cut for everyone else,
    so the invite never reaches anonymous visitors or scrapers."""
    if not html or '-->' not in html:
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
