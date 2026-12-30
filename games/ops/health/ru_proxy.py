"""Is ru.interoves.com reachable? Checked from AWS every minute.

ru.interoves.com is UltraVDS (Russia) → Tailscale relay → AWS. The relay
stalls for a minute or two a few times a day, and the VPS goes dark when its
prepaid balance runs out. UltraVDS itself cannot alert: api.telegram.org is
unreachable from it (infra/ru-proxy/README.md), so the integrations worker
probes the whole chain from AWS instead (AWS → UltraVDS nginx → Tailscale →
AWS → this app). Connections opened from AWS to UltraVDS are not throttled.

A scheduled ``ru_proxy.health_check`` message (EventBridge Scheduler,
``interoves-ru-proxy-health``, every minute) runs one probe. After
FAILS_TO_ALERT failed checks in a row the admin chat gets one message, and one
more when the site is back, with the outage length. State lives in the cache:
losing it costs at most a repeated or a missing recovery message.

A probe that gets no answer does not prove an outage. RU-side filtering drops
the replies to some AWS addresses, and every deploy gives the integrations
task a new one (2026-12-23, 2026-12-29: a third of the probes got through),
while users, who never take that path, were fine. So UltraVDS vouches for
itself: every 30 s its ts-health-monitor GETs /health/live/ through its own
nginx and the tunnel with VPS_USER_AGENT, and says how long ago the last
outside request reached nginx (VISITOR_AGE_HEADER). The view records both in
the shared cache (``record_vps_beat``). An unanswered probe is then

- ``path``: beat and visitors are recent. Not an outage, only logged;
- ``inbound``: the beat is recent, but nobody from outside gets through;
- ``dark``: no beat either.

An HTTP error means the probe did reach nginx, so it always counts. If the
probe succeeds but the beat has been missing for MONITOR_SILENT_SECONDS, the
monitor itself is broken, and the admin chat is told once.

Anyone can send that User-Agent and so could hide an outage from this check;
it guards against accidents, not attackers.
"""

from __future__ import annotations

import logging
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.core.cache import cache, caches

logger = logging.getLogger(__name__)

DEFAULT_URL = 'https://ru.interoves.com/health/live/'
FAILS_TO_ALERT = 2
TIMEOUT_SECONDS = 15
STATE_KEY = 'ru_proxy:health:v2'
STATE_TTL_SECONDS = 7 * 24 * 60 * 60
USER_AGENT = 'interoves-ru-proxy-health/1'

# Sent by infra/ru-proxy/ultravds/ts-health-monitor.sh every 30 s.
VPS_USER_AGENT = 'interoves-ru-vps-health/1'
VPS_BEAT_KEY = 'ru_proxy:vps_beat:v1'
VPS_BEAT_TTL_SECONDS = 60 * 60
VPS_BEAT_FRESH_SECONDS = 120
MONITOR_SILENT_SECONDS = 30 * 60
VISITOR_AGE_HEADER = 'X-Interoves-Visitor-Age'
VPS_VISITOR_KEY = 'ru_proxy:vps_visitor:v1'
# The longest gap between outside requests over 2026-12-16..30 was 5.6 min.
VISITOR_FRESH_SECONDS = 15 * 60


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    detail: str
    seconds: float


def probe(url: str, timeout: float = TIMEOUT_SECONDS) -> ProbeResult:
    started = time.monotonic()
    request = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (fixed https URL)
            status = response.status
    except urllib.error.HTTPError as exc:
        return ProbeResult(False, 'http {}'.format(exc.code), time.monotonic() - started)
    except (socket.timeout, TimeoutError):
        return ProbeResult(False, 'timeout', time.monotonic() - started)
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return ProbeResult(False, 'timeout', time.monotonic() - started)
        return ProbeResult(False, 'connect: {}'.format(reason), time.monotonic() - started)
    except OSError as exc:
        return ProbeResult(False, 'connect: {}'.format(exc), time.monotonic() - started)
    seconds = time.monotonic() - started
    if status == 200:
        return ProbeResult(True, 'http 200', seconds)
    return ProbeResult(False, 'http {}'.format(status), seconds)


def record_vps_beat(now: datetime, visitor_age: str | None = None) -> None:
    """UltraVDS reached this app through its nginx (see the module docstring)."""
    try:
        shared = caches['shared']
        shared.set(VPS_BEAT_KEY, now.isoformat(), timeout=VPS_BEAT_TTL_SECONDS)
        if visitor_age and visitor_age.isascii() and visitor_age.isdigit() and len(visitor_age) <= 7:
            seen = now - timedelta(seconds=int(visitor_age))
            shared.set(VPS_VISITOR_KEY, seen.isoformat(), timeout=VPS_BEAT_TTL_SECONDS)
    except Exception:
        logger.warning('ru proxy health: could not record the VPS beat', exc_info=True)


def _shared_time(key: str) -> datetime | None:
    try:
        raw = caches['shared'].get(key)
        return datetime.fromisoformat(raw) if raw else None
    except Exception:
        logger.warning('ru proxy health: could not read %s', key, exc_info=True)
        return None


def _is_recent(seen: datetime | None, now: datetime, seconds: int) -> bool:
    return seen is not None and (now - seen).total_seconds() <= seconds


def _verdict(result: ProbeResult, *, beat_fresh: bool, visitors_fresh: bool) -> str:
    """'ok', 'http', 'path', 'inbound' or 'dark' (see the module docstring)."""
    if result.ok:
        return 'ok'
    if result.detail.startswith('http '):
        return 'http'
    if not beat_fresh:
        return 'dark'
    return 'path' if visitors_fresh else 'inbound'


def _likely_cause(verdict: str, detail: str) -> str:
    if detail in ('http 502', 'http 504'):
        return 'UltraVDS отвечает, но не достаёт до AWS: скорее всего, завис канал Tailscale.'
    if verdict == 'inbound':
        return (
            'UltraVDS жив и сам достаёт до AWS, но снаружи до него уже {} мин не дошёл '
            'ни один запрос: похоже, закрыт входящий доступ.'
        ).format(VISITOR_FRESH_SECONDS // 60)
    if verdict == 'dark':
        return 'UltraVDS не отвечает и сам не выходит на связь: сервер, сеть, Tailscale или баланс UltraVDS.'
    return 'Ответ пришёл, но не 200: проверьте nginx на UltraVDS и сам сайт.'


def _send(text: str) -> bool:
    from games.ops.telegram.bot.notify import send_admin_message

    try:
        return bool(send_admin_message(text, force=True))
    except Exception:
        logger.exception('ru proxy health: admin message failed')
        return False


def _minutes_between(start_iso: str, end: datetime) -> int:
    try:
        start = datetime.fromisoformat(start_iso)
    except (TypeError, ValueError):
        return 0
    return max(1, round((end - start).total_seconds() / 60))


def run_ru_proxy_health_check(*, now: datetime, probe_fn=probe) -> dict:
    url = getattr(settings, 'RU_PROXY_HEALTH_URL', '') or DEFAULT_URL
    result = probe_fn(url)
    state = cache.get(STATE_KEY) or {}
    beat = _shared_time(VPS_BEAT_KEY)
    beat_fresh = _is_recent(beat, now, VPS_BEAT_FRESH_SECONDS)
    verdict = _verdict(
        result, beat_fresh=beat_fresh,
        visitors_fresh=_is_recent(_shared_time(VPS_VISITOR_KEY), now, VISITOR_FRESH_SECONDS),
    )

    if verdict in ('ok', 'path'):
        # A beat from before the last failure says nothing about now.
        last_fail = state.get('last_fail_at')
        if verdict == 'ok' or not last_fail or beat > datetime.fromisoformat(last_fail):
            if state.get('alerted'):
                _send(
                    'ru.interoves.com снова доступен. Сбой длился ~{} мин, с {} UTC.'.format(
                        _minutes_between(state.get('down_since') or '', now),
                        (state.get('down_since') or '?')[11:16],
                    )
                )
            for key in ('fails', 'alerted', 'down_since', 'last_fail_at'):
                state.pop(key, None)
    else:
        fails = int(state.get('fails') or 0) + 1
        state['fails'] = fails
        state['last_fail_at'] = now.isoformat()
        state.setdefault('down_since', now.isoformat())
        if fails >= FAILS_TO_ALERT and not state.get('alerted'):
            state['alerted'] = _send(
                'ru.interoves.com недоступен: {} проверки подряд, последняя — {}.\n{}'.format(
                    fails, result.detail, _likely_cause(verdict, result.detail),
                )
            )

    if beat_fresh:
        state.pop('silent_since', None)
        state.pop('silent_alerted', None)
    else:
        since = state.setdefault('silent_since', now.isoformat())
        silent = (now - datetime.fromisoformat(since)).total_seconds()
        if verdict == 'ok' and silent >= MONITOR_SILENT_SECONDS and not state.get('silent_alerted'):
            state['silent_alerted'] = _send(
                'ru.interoves.com работает, но монитор на UltraVDS молчит уже {} мин. '
                'Проверьте ts-health-monitor.timer и /var/log/interoves/ts-health.log.'.format(round(silent / 60))
            )

    cache.set(STATE_KEY, state, timeout=STATE_TTL_SECONDS)
    logger.info(
        'ru_proxy_health verdict=%s detail=%s seconds=%.2f beat_fresh=%s fails=%s alerted=%s',
        verdict, result.detail, result.seconds, beat_fresh, state.get('fails', 0), bool(state.get('alerted')),
    )
    return {'ok': verdict in ('ok', 'path'), 'verdict': verdict, 'detail': result.detail, 'fails': state.get('fails', 0)}
