"""Build client-safe redacted views of a censorly puzzle."""

from __future__ import annotations

import hashlib
import threading
from collections import OrderedDict
from typing import Any, Iterable

from games.puzzles.censorly.ids import CENSORLY_SHOW_MASK_ENDINGS
from games.puzzles.censorly.text.normalize import is_hintable_ending
from games.puzzles.censorly.text.tokenize import (
    all_tokens,
    content_token_open_at_start,
    title_content_lemmas,
)


def _token_public(
    tok: dict[str, Any],
    *,
    revealed_lemmas: set[str],
    last_lemma: str | None,
    hinted_lemmas: set[str],
    won: bool,
    title_lemmas: set[str],
    title_related_lemmas: set[str],
    show_endings: bool,
    no_hint_ids: frozenset[int] | set[int] = frozenset(),
    title_letters: dict[str, int] | None = None,
) -> dict[str, Any]:
    # Flags are sent only when true: a 7k-token article otherwise spends a
    # third of its JSON on "in_title":false, "guessed":false, "hinted":false.
    # The client reads all of them as truthiness checks.
    kind = tok.get('kind') or 'content'
    out: dict[str, Any] = {
        'id': tok['id'],
        'kind': kind,
    }
    if tok.get('in_title'):
        out['in_title'] = True
    if tok.get('in_heading'):
        out['in_heading'] = True
        try:
            level = int(tok.get('heading_level') or 0)
        except (TypeError, ValueError):
            level = 0
        if 2 <= level <= 6:
            out['heading_level'] = level
    if tok.get('in_quote'):
        out['in_quote'] = True
    if tok.get('script'):
        # A hidden index: its mask is drawn as small as the index itself.
        out['script'] = tok['script']
    if kind == 'block':
        # Table, collapsed block or code edge: the client needs its shape only.
        out['block'] = tok.get('block') or ''
        for key in ('colspan', 'rowspan', 'open'):
            if tok.get(key):
                out[key] = tok[key]
        out['text'] = ''
        out['revealed'] = True
        return out
    # Always-open structural tokens (legacy `heading` = whole section title blob).
    if kind in ('space', 'punct', 'stop', 'heading', 'heading_break'):
        out['text'] = tok.get('display') or tok.get('surface') or ''
        out['revealed'] = True
        return out

    if content_token_open_at_start(tok):
        lemma = tok.get('lemma') or ''
        # Function words are shown from the start: no guess opened them, and
        # the report form must not ask which guess did.
        out['open_at_start'] = True
        if lemma and lemma in title_lemmas:
            out['title_lemma'] = True
        elif lemma and lemma in title_related_lemmas:
            out['title_related'] = True
        out['text'] = tok.get('display') or tok.get('surface') or ''
        out['revealed'] = True
        return out

    lemma = tok.get('lemma') or ''
    length = int(tok.get('length') or 0)
    out['length'] = length
    if lemma and lemma in title_lemmas:
        out['title_lemma'] = True
    elif lemma and lemma in title_related_lemmas:
        out['title_related'] = True
    player_opened = bool(lemma and lemma in revealed_lemmas)
    is_open = won or player_opened
    out['revealed'] = bool(is_open)
    if not is_open and tok['id'] in no_hint_ids:
        out['no_hint'] = True
    if player_opened:
        out['guessed'] = True
    if lemma and lemma in hinted_lemmas:
        out['hinted'] = True
    if is_open:
        out['lemma'] = lemma
        out['text'] = tok.get('display') or tok.get('surface') or ''
        if last_lemma and lemma == last_lemma:
            out['just_revealed'] = True
    else:
        opened = _opened_letters(tok, title_letters)
        if opened:
            out['opened_letters'] = opened
        ending, stem_len = _mask_ending(tok) if show_endings else ('', 0)
        if ending:
            out['ending'] = ending
            if stem_len > 0:
                out['stem_length'] = stem_len
    return out


def _mask_ending(tok: dict[str, Any]) -> tuple[str, int]:
    """The ending a mask may show and the stored stem length; ('', 0) without one."""
    ending = (tok.get('ending') or '').strip()
    length = int(tok.get('length') or 0)
    try:
        stem_len = int(tok.get('stem_length') or 0)
    except (TypeError, ValueError):
        stem_len = 0
    # Re-validate so older puzzles drop noisy one-letter / irregular tails.
    stem_guess = ''
    if stem_len > 0:
        stem_guess = 'x' * stem_len
    elif ending and length > len(ending):
        stem_guess = 'x' * (length - len(ending))
    if ending and is_hintable_ending(ending, stem=stem_guess):
        return ending, stem_len
    return '', 0


def _sellable_letters(tok: dict[str, Any]) -> str:
    """First letters of a title word a hint may open.

    The ending is already on the mask, and one letter always stays hidden.
    """
    text = str(tok.get('display') or tok.get('surface') or '')
    letters = ''.join(ch for ch in text if ch.isalnum())
    ending = _mask_ending(tok)[0] if CENSORLY_SHOW_MASK_ENDINGS else ''
    return letters[:max(0, len(letters) - len(ending) - 1)]


def _opened_letters(tok: dict[str, Any], title_letters: dict[str, int] | None) -> str:
    count = int((title_letters or {}).get(str(tok.get('id'))) or 0)
    return _sellable_letters(tok)[:count] if count > 0 else ''


def next_title_letter(
    payload: dict[str, Any], revealed: Iterable[str], title_letters: dict[str, int] | None,
) -> dict[str, Any] | None:
    """The hidden title word whose next letter a hint opens, or None."""
    revealed = set(revealed)
    for tok in payload.get('title_tokens') or []:
        if tok.get('kind') != 'content' or content_token_open_at_start(tok):
            continue
        if tok.get('lemma') in revealed:
            continue
        if len(_opened_letters(tok, title_letters)) < len(_sellable_letters(tok)):
            return tok
    return None


def build_public_view(
    payload: dict[str, Any],
    *,
    revealed_lemmas: Iterable[str] | None = None,
    last_lemma: str | None = None,
    hinted_lemmas: Iterable[str] | None = None,
    won: bool = False,
    show_endings: bool | None = None,
    title_letters: dict[str, int] | None = None,
) -> dict[str, Any]:
    revealed = {str(x) for x in (revealed_lemmas or []) if x}
    hinted = {str(x) for x in (hinted_lemmas or []) if x}
    # Bright lock: the title word itself in any form. Dim lock: words the
    # title word opens through a root or another relation.
    title_lemmas = title_content_lemmas(payload) | title_lexeme_lemmas(payload)
    title_related_lemmas = title_opening_lemmas(payload) - title_lemmas
    endings_on = CENSORLY_SHOW_MASK_ENDINGS if show_endings is None else bool(show_endings)
    no_hint_ids = set() if won else lead_bracket_token_ids(payload)
    title = [
        _token_public(
            t, revealed_lemmas=revealed, last_lemma=last_lemma, hinted_lemmas=hinted, won=won,
            title_lemmas=title_lemmas, title_related_lemmas=title_related_lemmas,
            show_endings=endings_on, title_letters=title_letters,
        )
        for t in (payload.get('title_tokens') or [])
    ]
    body = [
        _token_public(
            t, revealed_lemmas=revealed, last_lemma=last_lemma, hinted_lemmas=hinted, won=won,
            title_lemmas=title_lemmas, title_related_lemmas=title_related_lemmas,
            show_endings=endings_on, no_hint_ids=no_hint_ids,
        )
        for t in (payload.get('body_tokens') or [])
    ]
    needed = title_content_lemmas(payload)
    opened_title = needed <= revealed if needed else won
    return {
        'title_tokens': title,
        'body_tokens': body,
        'title_complete': bool(won or opened_title),
        'wiki_title': payload.get('wiki_title') if won else None,
        'show_mask_endings': endings_on,
    }


def lemmas_matching_guess(
    payload: dict[str, Any], guess_lemma: str, guess_norm: str, *,
    cache_key=None, tokens=None,
) -> set[str]:
    """Stored lemmas of the puzzle's tokens that the guess opens."""
    from games.puzzles.censorly.lexical.match import matching_lemmas

    tokens = all_tokens(payload) if tokens is None else tokens
    return matching_lemmas(tokens, guess_norm or guess_lemma, cache_key=cache_key)


_OPEN_BRACKETS = '(['
_CLOSE_BRACKETS = ')]'
_SENTENCE_ENDS = '.!?…'


def lead_bracket_token_ids(payload: dict[str, Any]) -> set[int]:
    """Ids of the words inside brackets in the article's first sentence.

    The lead's brackets hold the original-language name, the transcription
    or the life dates of the subject, so a hint there gives the title away.
    A full stop inside brackets («лат.», «англ.») does not end the sentence;
    a line break always does.
    """
    out: set[int] = set()
    depth = 0
    for tok in payload.get('body_tokens') or ():
        kind = tok.get('kind') or 'content'
        surface = str(tok.get('surface') or '')
        if kind in ('block', 'heading', 'heading_break') or tok.get('in_heading'):
            if out or depth:
                break
            continue
        if kind == 'space':
            if '\n' in surface:
                break
            continue
        if kind == 'punct':
            ended = False
            for char in surface:
                if char in _OPEN_BRACKETS:
                    depth += 1
                elif char in _CLOSE_BRACKETS:
                    depth = max(0, depth - 1)
                elif char in _SENTENCE_ENDS and depth == 0:
                    ended = True
            if ended:
                break
            continue
        if depth and kind == 'content':
            out.add(int(tok['id']))
    return out


def title_opening_lemmas(payload: dict[str, Any]) -> set[str]:
    """Lemmas that guessing any title word would reveal in this puzzle."""
    from games.puzzles.censorly.text.flags import open_pronouns_enabled

    title_rows = tuple(
        (str(token.get('surface') or ''), str(token.get('lemma') or ''))
        for token in (payload.get('title_tokens') or [])
        if token.get('kind') == 'content' and not content_token_open_at_start(token)
    )
    body_rows = tuple(sorted({
        (str(token.get('lemma') or ''), str(token.get('surface') or ''))
        for token in (payload.get('body_tokens') or [])
        if token.get('kind') == 'content' and token.get('lemma') and token.get('surface')
    }))
    pronouns = open_pronouns_enabled()
    return set(_memo(
        _title_opening_memo,
        ('opening', _rows_digest(title_rows, body_rows), pronouns),
        lambda: _title_opening_lemmas_cached(title_rows, body_rows, pronouns),
    ))


def title_lexeme_lemmas(payload: dict[str, Any]) -> set[str]:
    """Body lemmas whose tokens are forms of a hidden title word.

    Stored lemmas come from pymorphy's top reading, which can split one
    lexeme: «Граната» and «гранаты» get «гранат», «гранату» gets «граната».
    """
    title_rows = tuple(sorted({
        (str(token.get('surface') or ''), str(token.get('lemma') or ''))
        for token in (payload.get('title_tokens') or [])
        if token.get('kind') == 'content' and not content_token_open_at_start(token)
    }))
    # Only words the title already opens can be one of its forms.
    opening = title_opening_lemmas(payload)
    body_rows = tuple(sorted({
        (str(token.get('lemma') or ''), str(token.get('surface') or ''))
        for token in (payload.get('body_tokens') or [])
        if token.get('kind') == 'content' and token.get('lemma') in opening
        and token.get('surface')
    }))
    return set(_memo(
        _title_lexeme_memo,
        ('lexeme', _rows_digest(title_rows, body_rows)),
        lambda: _title_lexeme_lemmas_cached(title_rows, body_rows),
    ))


# Every play page needs these per-article sets; computing one runs the
# matcher over each body lemma (~1.6 s). A 16-entry LRU keyed by the full
# rows cycled through the ~40 archive puzzles, so archive pages paid it on
# almost every view. Key by a digest instead: the values are small sets.
_MEMO_SIZE = 512
_memo_lock = threading.Lock()
_title_opening_memo: OrderedDict = OrderedDict()
_title_lexeme_memo: OrderedDict = OrderedDict()


def _rows_digest(*rows) -> bytes:
    return hashlib.blake2b(repr(rows).encode('utf-8'), digest_size=16).digest()


def _shared_key(key) -> str:
    from django.conf import settings

    version = getattr(settings, 'SITE_DEPLOY_VERSION', '') or 'dev'
    digest = hashlib.blake2b(repr(key).encode('utf-8'), digest_size=16).hexdigest()
    return 'censorly:title-sets:{}:{}'.format(version, digest)


def _shared_get(key):
    try:
        from django.core.cache import caches

        return caches['shared'].get(_shared_key(key))
    except Exception:
        return None


def _shared_set(key, value) -> None:
    try:
        from django.core.cache import caches

        caches['shared'].set(_shared_key(key), value, 24 * 60 * 60)
    except Exception:
        pass


def _memo(cache: OrderedDict, key, build):
    """Process LRU, then the shared cache (lexical data only changes with a
    deploy, so the deploy version scopes it), then the matcher."""
    with _memo_lock:
        hit = cache.get(key)
        if hit is not None:
            cache.move_to_end(key)
            return hit
    value = _shared_get(key)
    if value is None:
        value = build()
        _shared_set(key, value)
    with _memo_lock:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > _MEMO_SIZE:
            cache.popitem(last=False)
    return value


def _title_lexeme_lemmas_cached(
    title_rows: tuple[tuple[str, str], ...],
    body_rows: tuple[tuple[str, str], ...],
) -> frozenset[str]:
    from games.puzzles.censorly.lexical.match import same_word

    title_lemmas = {lemma for _surface, lemma in title_rows if lemma}
    out = set()
    for lemma, surface in body_rows:
        if lemma in title_lemmas or lemma in out:
            continue
        if any(same_word(title_surface, surface, lemma) for title_surface, _ in title_rows):
            out.add(lemma)
    return frozenset(out)


def _title_opening_lemmas_cached(
    title_rows: tuple[tuple[str, str], ...],
    body_rows: tuple[tuple[str, str], ...],
    _pronouns_enabled: bool,
) -> frozenset[str]:
    # Keep the switch in the cache key; the matcher reads it from settings.
    title_tokens = [
        {'kind': 'content', 'surface': surface, 'lemma': lemma}
        for surface, lemma in title_rows
    ]
    title_lemmas = {lemma for _surface, lemma in title_rows if lemma}
    protected = set(title_lemmas)
    title_payload = {'title_tokens': title_tokens, 'body_tokens': []}
    for lemma, surface in body_rows:
        if lemmas_matching_guess(title_payload, lemma, surface) & title_lemmas:
            protected.add(lemma)
    return frozenset(protected)


def count_hits(payload: dict[str, Any], lemma: str) -> int:
    if not lemma:
        return 0
    return sum(
        1
        for tok in all_tokens(payload)
        if tok.get('kind') == 'content' and tok.get('lemma') == lemma
    )


def newly_revealed_ids(payload: dict[str, Any], lemma: str) -> list[int]:
    return [
        int(tok['id'])
        for tok in all_tokens(payload)
        if tok.get('kind') == 'content' and tok.get('lemma') == lemma
    ]


def token_ids_for_guess(
    payload: dict[str, Any], guess_lemma: str, guess_norm: str, *,
    cache_key=None, tokens=None, ids_by_lemma=None,
) -> list[int]:
    """Content tokens this guess opens, in reading order.

    One guess can open several stored lemmas. History clicks walk this list,
    not only the primary lemma of the typed word.
    """
    matched = lemmas_matching_guess(
        payload, guess_lemma, guess_norm, cache_key=cache_key, tokens=tokens,
    )
    if not matched:
        return []
    if ids_by_lemma is not None:
        return sorted(token_id for lemma in matched for token_id in ids_by_lemma.get(lemma, ()))
    tokens = all_tokens(payload) if tokens is None else tokens
    return [
        int(tok['id'])
        for tok in tokens
        if tok.get('kind') == 'content' and (tok.get('lemma') or '') in matched
    ]


def token_by_id(payload: dict[str, Any], token_id: int) -> dict[str, Any] | None:
    for tok in all_tokens(payload):
        if int(tok.get('id', -1)) == int(token_id):
            return tok
    return None


_SHARE_RUN_LIMIT = 2800


def share_mask_runs(
    tokens: Iterable[dict[str, Any]] | None,
    *,
    first_paragraph: bool = False,
) -> list[dict[str, Any]]:
    """Unsolved play view: open stop/punct, content words as length masks.

    Paragraph breaks and section headings stay in the run list so the story
    card can keep going until the sheet is full. ``first_paragraph`` stops
    at the first break, for callers that only want the lead.
    """
    runs: list[dict[str, Any]] = []
    started = False
    budget = 0
    stop = False

    def push_text(text: str) -> None:
        nonlocal budget
        if not text:
            return
        if runs and runs[-1].get('kind') == 'text':
            runs[-1]['text'] += text
        else:
            runs.append({'kind': 'text', 'text': text})
        budget += len(text)

    def push_break() -> None:
        nonlocal stop
        if first_paragraph and started:
            stop = True
            return
        if not started:
            return
        if runs and runs[-1].get('kind') == 'text':
            trimmed = str(runs[-1].get('text') or '').rstrip()
            if trimmed:
                runs[-1]['text'] = trimmed
            else:
                runs.pop()
        if runs and runs[-1].get('kind') != 'break':
            runs.append({'kind': 'break'})

    for tok in tokens or []:
        if stop or budget >= _SHARE_RUN_LIMIT:
            break
        if not isinstance(tok, dict):
            continue
        kind = tok.get('kind') or ''
        if kind in ('heading_break', 'heading', 'block'):
            push_break()
            continue
        text = str(tok.get('text') or '')
        if '\n' in text:
            push_break()
            continue
        if kind in ('content', 'symbol') and not tok.get('revealed'):
            try:
                length = int(tok.get('length') or 0)
            except (TypeError, ValueError):
                length = 0
            if length <= 0:
                continue
            started = True
            run: dict[str, Any] = {'kind': 'mask', 'length': length}
            ending = str(tok.get('ending') or '').strip()
            if ending:
                run['ending'] = ending
            if tok.get('title_lemma'):
                run['title'] = True
            runs.append(run)
            budget += length
        elif text:
            if text.strip():
                started = True
            elif not started:
                continue
            push_text(text)
    while runs and runs[-1].get('kind') == 'break':
        runs.pop()
    while runs and runs[-1].get('kind') == 'text':
        trimmed = str(runs[-1].get('text') or '').rstrip()
        if trimmed == runs[-1].get('text'):
            break
        if trimmed:
            runs[-1]['text'] = trimmed
            break
        runs.pop()
    return runs


def unsolved_share_runs(puzzle: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Title and article body as they look before any guess.

    The body keeps later paragraphs and headings. The card draws as many
    lines as fit and ends with an ellipsis.
    """
    view = build_public_view(puzzle, revealed_lemmas=(), won=False)
    return (
        share_mask_runs(view.get('title_tokens')),
        share_mask_runs(view.get('body_tokens')),
    )
