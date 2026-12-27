"""Буквы ответов, которые игрок знает наверняка из алфавитного порядка списка.

Список ответов отсортирован, длины видны, часть слов найдена, у части открыты
первые буквы. Для каждого слова считаем самое раннее и самое позднее по алфавиту
значение, при котором весь список ещё стоит по порядку. Любое слово между ними
начинается с их общего начала, поэтому оно и есть известные буквы. Буквы доски
не учитываются: только алфавит.

Страница считает то же сама (``knownLetterCounts`` в new_word_salad.js), чтобы
буквы появлялись сразу; совпадение держит contracts/word_salad_known_letters.json.
"""

from os.path import commonprefix

_SCRIPTS = (
    '0123456789',
    'ABCDEFGHIJKLMNOPQRSTUVWXYZ',
    'АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ',
    ''.join(chr(code) for code in range(0x0531, 0x0557)) + '\u0587',
)


def _alphabet_of(words):
    """Алфавиты, буквы которых есть в ответах, в порядке сортировки списка."""
    used = set().union(*words)
    return ''.join(script for script in _SCRIPTS if used & set(script))


def _next_after(bound, prefix, length, alphabet):
    """Самое раннее слово этой длины с этим началом строго после ``bound``."""
    first, last = alphabet[0], alphabet[-1]
    word = prefix.ljust(length, first)
    if word > bound:
        return word
    if not bound.startswith(prefix):
        return None
    if len(bound) < length:
        return bound.ljust(length, first)
    stem = bound[:length].rstrip(last)
    if len(stem) <= len(prefix):
        return None
    return (stem[:-1] + alphabet[alphabet.index(stem[-1]) + 1]).ljust(length, first)


def _last_before(bound, prefix, length, alphabet):
    """Самое позднее слово этой длины с этим началом строго перед ``bound``."""
    first, last = alphabet[0], alphabet[-1]
    word = prefix.ljust(length, last)
    if bound is None or word < bound:
        return word
    if not bound.startswith(prefix):
        return None
    if len(bound) > length:
        return bound[:length]
    stem = bound.rstrip(first)
    if len(stem) <= len(prefix):
        return None
    return (stem[:-1] + alphabet[alphabet.index(stem[-1]) - 1]).ljust(length, last)


def known_letter_counts(words, revealed):
    """Сколько первых букв каждого слова известно игроку.

    ``words`` — нормализованные ответы по алфавиту, ``revealed`` — сколько букв
    каждого уже открыто (у найденного слова все).
    """
    if not words:
        return []
    alphabet = _alphabet_of(words)
    prefixes = [word[:count] for word, count in zip(words, revealed)]
    lows, highs = [], []
    bound = ''
    for word, prefix in zip(words, prefixes):
        bound = _next_after(bound, prefix, len(word), alphabet)
        if bound is None:
            return list(revealed)
        lows.append(bound)
    bound = None
    for word, prefix in zip(reversed(words), reversed(prefixes)):
        bound = _last_before(bound, prefix, len(word), alphabet)
        if bound is None:
            return list(revealed)
        highs.append(bound)
    return [len(commonprefix(pair)) for pair in zip(lows, reversed(highs))]
