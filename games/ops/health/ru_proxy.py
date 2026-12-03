"""Is ru.interoves.com reachable? Checked from AWS every minute.

ru.interoves.com is UltraVDS (Russia) → Tailscale relay → AWS. The relay
stalls for a minute or two a few times a day, and the VPS goes dark when its
prepaid balance runs out. UltraVDS itself cannot alert: api.telegram.org is
unreachable from it (infra/ru-proxy/README.md), so the integrations worker
probes the whole chain from AWS instead (AWS → UltraVDS nginx → Tailscale →
AWS → this app). Connections opened from AWS to UltraVDS are not throttled.

A scheduled ``ru_proxy.health_check`` message (EventBridge Scheduler,
``interoves-ru-proxy-health``, every minute) runs one probe. After
FAILS_TO_ALERT failed probes in a row the admin chat gets one message, and one
more when a probe succeeds again, with the outage length. State lives in the
cache: losing it costs at most a repeated or a missing recovery message.
"""

from __future__ import annotations

import logging
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

DEFAULT_URL = 'https://ru.interoves.com/health/live/'
FAILS_TO_ALERT = 2
TIMEOUT_SECONDS = 15
STATE_KEY = 'ru_proxy:health:v1'
STATE_TTL_SECONDS = 7 * 24 * 60 * 60
USER_AGENT = 'interoves-ru-proxy-health/1'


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


def _likely_cause(detail: str) -> str:
    if detail in ('http 502', 'http 504'):
        return 'UltraVDS отвечает, но не достаёт до AWS: скорее всего, завис канал Tailscale.'
    if detail == 'timeout' or detail.startswith('connect:'):
        return 'UltraVDS не отвечает: сервер, сеть или баланс UltraVDS.'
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
    fails = int(state.get('fails') or 0)

    if result.ok:
        if state.get('alerted'):
            minutes = _minutes_between(state.get('down_since') or '', now)
            _send(
                'ru.interoves.com снова доступен из AWS. Сбой длился ~{} мин, с {} UTC.'.format(
                    minutes, (state.get('down_since') or '?')[11:16],
                )
            )
        state = {'fails': 0}
    else:
        fails += 1
        state['fails'] = fails
        state.setdefault('down_since', now.isoformat())
        state['last_detail'] = result.detail
        if fails >= FAILS_TO_ALERT and not state.get('alerted'):
            state['alerted'] = _send(
                'ru.interoves.com недоступен из AWS: {} проверки подряд, последняя — {}.\n{}'.format(
                    fails, result.detail, _likely_cause(result.detail),
                )
            )
    cache.set(STATE_KEY, state, timeout=STATE_TTL_SECONDS)
    logger.info(
        'ru_proxy_health ok=%s detail=%s seconds=%.2f fails=%s alerted=%s',
        result.ok, result.detail, result.seconds, state.get('fails', 0), bool(state.get('alerted')),
    )
    return {'ok': result.ok, 'detail': result.detail, 'fails': state.get('fails', 0)}
