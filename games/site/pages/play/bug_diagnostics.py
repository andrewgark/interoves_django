"""The browser's side of a bug report: device, page state, recent JS errors.

``static/js/client_diagnostics.js`` collects it when the player sends a
report (``diagnostics`` POST field, JSON). The client is not trusted: the
payload is size-capped and pruned to plain scalars, and the device comes from
the User-Agent header, normalized the way the auth logs keep it (the raw
header is not stored).

Bug #556 (2026-12-29): a Цензурка's text vanished on an iPhone; finding even
the browser took a CloudWatch search by IP.
"""

from __future__ import annotations

import json
from typing import Any

from django.conf import settings

from games.site.http.auth_observability import normalized_user_agent

METADATA_KEY = 'client'
MAX_RAW_LENGTH = 16_000
MAX_DEPTH = 4
MAX_KEYS = 40
MAX_ITEMS = 10
MAX_TEXT = 300


def _pruned(value: Any, depth: int = 0) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value if value == value and abs(value) < 1e15 else None
    if isinstance(value, str):
        return value[:MAX_TEXT]
    if depth >= MAX_DEPTH:
        return None
    if isinstance(value, list):
        return [_pruned(item, depth + 1) for item in value[:MAX_ITEMS]]
    if isinstance(value, dict):
        return {
            str(key)[:60]: _pruned(item, depth + 1)
            for key, item in list(value.items())[:MAX_KEYS]
        }
    return None


def parse_diagnostics(raw: str | None) -> dict | None:
    """The client's diagnostics, pruned; None when absent or malformed."""
    if not raw or len(raw) > MAX_RAW_LENGTH:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return _pruned(data)


def client_metadata(request) -> dict:
    """What goes into ``BugReport.metadata['client']`` for this request."""
    out = {
        'user_agent': normalized_user_agent(request.META.get('HTTP_USER_AGENT')),
        'server_version': getattr(settings, 'SITE_DEPLOY_VERSION', '') or '',
    }
    diagnostics = parse_diagnostics(request.POST.get('diagnostics'))
    if diagnostics is not None:
        out['diagnostics'] = diagnostics
    return out


def _client(metadata) -> dict:
    client = metadata.get(METADATA_KEY) if isinstance(metadata, dict) else None
    return client if isinstance(client, dict) else {}


def _errors(client: dict) -> list[dict]:
    diagnostics = client.get('diagnostics')
    errors = diagnostics.get('errors') if isinstance(diagnostics, dict) else None
    return [e for e in errors if isinstance(e, dict)] if isinstance(errors, list) else []


def device_label(metadata) -> str:
    """«Chrome 159, iPhone (iOS)»; empty when the report has no client data."""
    ua = _client(metadata).get('user_agent')
    if not isinstance(ua, dict):
        return ''
    browser = ' '.join(str(p) for p in (ua.get('browser_family'), ua.get('browser_major')) if p)
    device = ua.get('device_family') or ''
    os_family = ua.get('os_family') or ''
    where = device if not os_family or os_family == device else '{} ({})'.format(device, os_family)
    return ', '.join(p for p in (browser, where) if p and p != 'Other')


def client_summary_line(metadata) -> str:
    """One line for the admin chat: device and JS errors."""
    client = _client(metadata)
    if not client:
        return ''
    parts = [device_label(metadata) or 'браузер не определён']
    if isinstance(client.get('diagnostics'), dict):
        errors = _errors(client)
        parts.append('ошибок JS: {}'.format(len(errors)) if errors else 'ошибок JS нет')
    else:
        parts.append('без диагностики страницы')
    return '; '.join(parts)


def _flat_rows(prefix: str, value: Any, rows: list) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            _flat_rows('{}.{}'.format(prefix, key) if prefix else key, item, rows)
        return
    if isinstance(value, list):
        text = ', '.join('—' if item is None else str(item) for item in value)
    elif value is None:
        text = '—'
    elif isinstance(value, bool):
        text = 'да' if value else 'нет'
    else:
        text = str(value)
    rows.append((prefix, text))


def diagnostic_view(metadata) -> dict | None:
    """Context for the support page; None when the report has no client data."""
    client = _client(metadata)
    if not client:
        return None
    diagnostics = client.get('diagnostics') if isinstance(client.get('diagnostics'), dict) else {}
    rows: list[tuple[str, str]] = []
    for key, value in diagnostics.items():
        if key != 'errors':
            _flat_rows(key, value, rows)
    return {
        'device': device_label(metadata),
        'server_version': client.get('server_version') or '',
        'has_diagnostics': bool(diagnostics),
        'errors': _errors(client),
        'rows': rows,
    }
