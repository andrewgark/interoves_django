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

A timeout does not prove the VPS is down. RU-side filtering sometimes drops
the replies to one AWS address: after a deploy the integrations task got a new
public IP, and from it only a third of the probes got through (2026-12-23),
while users and the tunnel were fine. So UltraVDS reports in the other way
too: its ts-health-monitor GETs /health/live/ through the tunnel every 30 s
with VPS_USER_AGENT, and that view records the time in the shared cache
(``record_vps_beat``). When the probe times out but the VPS was heard from
recently, the alert names the blocked path and this task's IP instead of
blaming the VPS. Anyone can send that User-Agent; the worst it does is change
the alert's wording and delay the recovery message, never suppress an alert.

From a blocked address a third of the probes still succeed, which used to send
a down/up pair every few minutes (2026-12-29). So a blocked-path outage ends
only after PATH_OKS_TO_RECOVER good probes in a row. If the proxy itself fails
meanwhile (FAILS_TO_ALERT such probes in a row), that is alerted separately.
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
from django.core.cache import cache, caches

logger = logging.getLogger(__name__)

DEFAULT_URL = 'https://ru.interoves.com/health/live/'
FAILS_TO_ALERT = 2
PATH_OKS_TO_RECOVER = 10
TIMEOUT_SECONDS = 15
STATE_KEY = 'ru_proxy:health:v1'
STATE_TTL_SECONDS = 7 * 24 * 60 * 60
USER_AGENT = 'interoves-ru-proxy-health/1'

# Sent by infra/ru-proxy/ultravds/ts-health-monitor.sh every 30 s.
VPS_USER_AGENT = 'interoves-ru-vps-health/1'
VPS_BEAT_KEY = 'ru_proxy:vps_beat:v1'
VPS_BEAT_TTL_SECONDS = 60 * 60
VPS_BEAT_FRESH_SECONDS = 120
EGRESS_IP_URL = 'https://checkip.amazonaws.com/'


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


def record_vps_beat(now: datetime) -> None:
    """UltraVDS reached this app through the tunnel (see the module docstring)."""
    try:
        caches['shared'].set(VPS_BEAT_KEY, now.isoformat(), timeout=VPS_BEAT_TTL_SECONDS)
    except Exception:
        logger.warning('ru proxy health: could not record the VPS beat', exc_info=True)


def vps_beat_age_seconds(now: datetime) -> int | None:
    try:
        raw = caches['shared'].get(VPS_BEAT_KEY)
        if not raw:
            return None
        return max(0, int((now - datetime.fromisoformat(raw)).total_seconds()))
    except Exception:
        logger.warning('ru proxy health: could not read the VPS beat', exc_info=True)
        return None


def egress_ip() -> str:
    """This task's public IP, the address UltraVDS sees the probe come from."""
    try:
        with urllib.request.urlopen(EGRESS_IP_URL, timeout=3) as response:  # noqa: S310 (fixed https URL)
            return response.read(64).decode('ascii', 'replace').strip() or '?'
    except Exception:
        return '?'


def _path_blocked(detail: str, beat_age: int | None) -> bool:
    """The probe got no answer, yet UltraVDS itself is reaching AWS."""
    return (
        (detail == 'timeout' or detail.startswith('connect:'))
        and beat_age is not None and beat_age <= VPS_BEAT_FRESH_SECONDS
    )


def _likely_cause(detail: str, *, beat_age: int | None = None, ip_fn=egress_ip) -> str:
    if detail in ('http 502', 'http 504'):
        return 'UltraVDS отвечает, но не достаёт до AWS: скорее всего, завис канал Tailscale.'
    if _path_blocked(detail, beat_age):
        return (
            'Но UltraVDS жив: {} с назад сам достучался до AWS через Tailscale, '
            'пользователи, скорее всего, не задеты. Режется путь AWS → UltraVDS '
            'для IP задачи integrations ({}). Обычно помогает перезапуск '
            'interoves-integrations-ecs (новый IP); если нет, блок шире и пройдёт сам. '
            'Следующее сообщение — после {} успешных проверок подряд или если откажет сам прокси.'
        ).format(beat_age, ip_fn(), PATH_OKS_TO_RECOVER)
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


def run_ru_proxy_health_check(*, now: datetime, probe_fn=probe, ip_fn=egress_ip) -> dict:
    url = getattr(settings, 'RU_PROXY_HEALTH_URL', '') or DEFAULT_URL
    result = probe_fn(url)
    state = cache.get(STATE_KEY) or {}
    fails = int(state.get('fails') or 0)

    if result.ok:
        oks = int(state.get('oks') or 0) + 1
        if oks == 1:
            state['up_since'] = now.isoformat()
        if state.get('alerted') and state.get('path') and oks < PATH_OKS_TO_RECOVER:
            state.update(fails=0, proxy_fails=0, oks=oks)
        else:
            if state.get('alerted'):
                minutes = _minutes_between(
                    state.get('down_since') or '', datetime.fromisoformat(state['up_since']),
                )
                _send(
                    'ru.interoves.com снова доступен из AWS. Сбой длился ~{} мин, с {} UTC.'.format(
                        minutes, (state.get('down_since') or '?')[11:16],
                    )
                )
            state = {'fails': 0}
    else:
        beat_age = vps_beat_age_seconds(now)
        path = _path_blocked(result.detail, beat_age)
        fails += 1
        state['fails'] = fails
        state['oks'] = 0
        state.setdefault('down_since', now.isoformat())
        state['last_detail'] = result.detail
        # Failures of the proxy itself, not of the path from this address.
        proxy_fails = 0 if path else int(state.get('proxy_fails') or 0) + 1
        state['proxy_fails'] = proxy_fails
        if proxy_fails == 1:
            state['proxy_down_since'] = now.isoformat()
        worse = bool(state.get('alerted') and state.get('path') and proxy_fails >= FAILS_TO_ALERT)
        if worse or (fails >= FAILS_TO_ALERT and not state.get('alerted')):
            sent = _send(
                'ru.interoves.com недоступен из AWS: {} проверки подряд, последняя — {}.\n{}'.format(
                    proxy_fails if worse else fails, result.detail,
                    _likely_cause(result.detail, beat_age=beat_age, ip_fn=ip_fn),
                )
            )
            if sent:
                state['alerted'] = True
                state['path'] = path
                if worse:
                    state['down_since'] = state['proxy_down_since']
    cache.set(STATE_KEY, state, timeout=STATE_TTL_SECONDS)
    logger.info(
        'ru_proxy_health ok=%s detail=%s seconds=%.2f fails=%s alerted=%s',
        result.ok, result.detail, result.seconds, state.get('fails', 0), bool(state.get('alerted')),
    )
    return {'ok': result.ok, 'detail': result.detail, 'fails': state.get('fails', 0)}
