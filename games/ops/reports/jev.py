"""Jev client shared by the evening reports and the offline article audit.

Answers are cached in ``CensorlyJudgeVerdict``. ``key`` hashes the model, the
prompt and the question, so a new prompt asks again. The column names are the
historical Censorly pair (``guess``, ``target``); other reports store the word
and the theme there, truncated.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

JEV_URL = 'https://api.typesafe.ai/v1/systemone'
JEV_MODEL = 'jev-1.14.0'
JEV_USD_PER_INPUT = 0.042 / 1_000_000

_ROOT = Path(__file__).resolve().parents[3]


class JevUnavailable(RuntimeError):
    """No Jev key: the judge cannot run."""


def jev_key() -> str:
    key = os.environ.get('TYPESAFE_API_KEY', '').strip()
    if key:
        return key
    path = _ROOT / 'secrets' / 'typesafe_api_key.txt'
    return path.read_text(encoding='utf-8').strip() if path.is_file() else ''


def require_key() -> str:
    key = jev_key()
    if not key:
        raise JevUnavailable('Jev key is missing: TYPESAFE_API_KEY or secrets/typesafe_api_key.txt')
    return key


def digest(*parts: str) -> str:
    return hashlib.sha1('\t'.join(parts).encode('utf-8')).hexdigest()


def jev(key: str, state: str, questions: dict) -> tuple[dict, int]:
    """One Jev call: answers by question id, and the input tokens it cost."""
    body = {'model': JEV_MODEL, 'state': state, 'questions': questions}
    request = urllib.request.Request(
        JEV_URL,
        data=json.dumps(body, ensure_ascii=False).encode('utf-8'),
        headers={'Authorization': 'Bearer {}'.format(key), 'Content-Type': 'application/json'},
        method='POST',
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                payload = json.loads(response.read().decode('utf-8'))
            return payload['answers'], int((payload.get('usage') or {}).get('input_tokens') or 0)
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    raise AssertionError('unreachable')


def calls_within_budget(max_usd: float, tokens_per_call: int) -> int:
    """How many calls fit in ``max_usd`` at the estimated input size."""
    if max_usd <= 0 or tokens_per_call <= 0:
        return 0
    return max(0, int(max_usd / (tokens_per_call * JEV_USD_PER_INPUT)))


class DbVerdictCache:
    """Verdict cache over ``CensorlyJudgeVerdict``. Same two methods as the TSV cache."""

    CHUNK = 500

    def lookup(self, keys: list[str]) -> dict[str, dict]:
        from games.models import CensorlyJudgeVerdict

        found: dict[str, dict] = {}
        unique = list(dict.fromkeys(keys))
        for start in range(0, len(unique), self.CHUNK):
            rows = CensorlyJudgeVerdict.objects.filter(key__in=unique[start:start + self.CHUNK])
            for row in rows.values('key', 'verdict', 'score', 'guess'):
                found[row['key']] = {
                    'verdict': row['verdict'], 'confidence': row['score'], 'guess': row['guess'],
                }
        return found

    def add(self, rows: list[dict]) -> None:
        from games.models import CensorlyJudgeVerdict

        CensorlyJudgeVerdict.objects.bulk_create(
            [
                CensorlyJudgeVerdict(
                    key=row['key'], model=row['model'][:32], prompt=row['prompt'][:16],
                    guess=str(row.get('guess') or '')[:128], target=str(row.get('target') or '')[:128],
                    verdict=str(row.get('verdict') or '')[:32],
                    score=float(row.get('confidence') or 0),
                    input_tokens=int(row.get('input_tokens') or 0),
                )
                for row in rows
            ],
            batch_size=self.CHUNK,
            ignore_conflicts=True,
        )
