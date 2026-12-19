"""FEAT-250 §3.5 — the genitive of a location name («Холм Эха» → «Холма Эха») for «со стороны …» / «в сторону …».

Location names are stored in the nominative only. The movement feed needs the genitive; the order of preference is
``Locations.name_genitive`` (admin / agent fill) → :func:`genitive` (this module) → the case-free slot
«локации «X»» (``movement_text``).

:func:`genitive` is a head-noun heuristic over pymorphy3 (which inflects words, not phrases): from the left, every
nominative adjective / participle that agrees with the next word is put into the genitive (number and gender kept),
then the head — the first nominative noun, or a substantivised adjective with nothing agreeing after it («Приёмная
Гильдии») — and the rest of the name is copied verbatim («Дом у реки» → «Дома у реки»). It answers ``None`` — "not
sure" — when a word it would change is not in the dictionary (invented world names such as «Хопфенау»), when no
nominative head leads the name, when the tail has a conjunction («Архив и библиотека»), or when the name carries
quotes, digits, Latin letters or hyphens.

pymorphy3 is loaded lazily on the first call (≈ 0.5 s, ≈ 20 MB). If it cannot be imported the module logs once and
always answers ``None``; the feed then still works with the admin field and the case-free slot.
"""

import logging
import re
import threading
from functools import lru_cache
from typing import Optional

logger = logging.getLogger("locations-service.location_cases")

CACHE_SIZE = 4096
# quotes, digits, Latin letters, hyphens / dashes → the heuristic does not try
_REFUSE = re.compile(r"[\"'«»„“”‘’0-9A-Za-z\-‐‑–—]")
_ADJECTIVES = ("ADJF", "PRTF")
_NOUN = "NOUN"
_NOMINATIVE = "nomn"
_GENITIVE = "gent"

_morph = None
_morph_failed = False
_morph_lock = threading.Lock()


def _analyzer():
    """The shared MorphAnalyzer, or ``None`` when pymorphy3 is unavailable (logged once)."""
    global _morph, _morph_failed
    if _morph is not None or _morph_failed:
        return _morph
    with _morph_lock:
        if _morph is None and not _morph_failed:
            try:
                import pymorphy3  # noqa: WPS433 — lazy on purpose (load time / memory)
                _morph = pymorphy3.MorphAnalyzer(lang="ru")
            except Exception as e:  # ImportError, a broken dictionary package, …
                _morph_failed = True
                logger.warning(f"location_cases: pymorphy3 unavailable ({type(e).__name__}); "
                               "location names are not auto-inflected")
    return _morph


def _match_case(source: str, word: str) -> str:
    if len(source) > 1 and source.isupper():
        return word.upper()
    if source[:1].isupper():
        return word[:1].upper() + word[1:]
    return word


_SKIP_GRAMMEMES = ("Abbr", "Init")  # «ПОРТ» as an abbreviation, initials
_GENDERS = ("masc", "femn", "neut")
# a conjunction in the tail («Архив и библиотека») would need a second head noun → not sure
_CONJUNCTIONS = frozenset({"и", "или", "либо", "да"})


def _usable(parse) -> bool:
    return not any(g in parse.tag for g in _SKIP_GRAMMEMES)


def _nominatives(morph, token: str, pos_set) -> list:
    return [p for p in morph.parse(token.lower())
            if p.tag.POS in pos_set and p.tag.case == _NOMINATIVE and _usable(p)]


def _agree(adjective, word) -> bool:
    """An adjective and the next word of a nominative group agree in number (and in gender in the singular)."""
    if adjective.tag.number != word.tag.number:
        return False
    if adjective.tag.number == "plur":
        return True
    ga, gw = adjective.tag.gender, word.tag.gender
    return ga not in _GENDERS or gw not in _GENDERS or ga == gw


def _agreeing_adjective(morph, token: str, next_token: Optional[str]):
    """The adjective parse of ``token`` that agrees with a nominative noun / adjective parse of ``next_token``."""
    if next_token is None:
        return None
    following = _nominatives(morph, next_token, (_NOUN,) + _ADJECTIVES)
    for adjective in _nominatives(morph, token, _ADJECTIVES):
        if any(_agree(adjective, w) for w in following):
            return adjective
    return None


def _inflect(morph, token: str, parse) -> Optional[str]:
    if parse is None or not morph.word_is_known(token.lower()):
        return None
    inflected = parse.inflect({_GENITIVE})
    if inflected is None:
        return None
    return _match_case(token, inflected.word)


@lru_cache(maxsize=CACHE_SIZE)
def _genitive_cached(name: str) -> Optional[str]:
    morph = _analyzer()
    if morph is None:
        return None
    tokens = name.split()
    out = []
    for index, token in enumerate(tokens):
        next_token = tokens[index + 1] if index + 1 < len(tokens) else None
        adjective = _agreeing_adjective(morph, token, next_token)
        if adjective is not None:
            word = _inflect(morph, token, adjective)
            if word is None:
                return None
            out.append(word)
            continue
        nouns = _nominatives(morph, token, (_NOUN,))
        # a substantivised adjective with no agreeing word after it is the head («Приёмная Гильдии»)
        head = nouns[0] if nouns else next(iter(_nominatives(morph, token, _ADJECTIVES)), None)
        word = _inflect(morph, token, head)
        tail = tokens[index + 1:]
        if word is None or any(t.lower() in _CONJUNCTIONS for t in tail):
            return None  # not a group we are sure of → the case-free slot
        out.append(word)
        out.extend(tail)
        return " ".join(out)
    return None  # adjectives only, no head


def genitive(name: Optional[str]) -> Optional[str]:
    """The genitive of a location name, or ``None`` when unsure (see the module docstring). Never raises."""
    if not name:
        return None
    clean = " ".join(str(name).split())
    if not clean or _REFUSE.search(clean):
        return None
    try:
        return _genitive_cached(clean)
    except Exception:  # never break the feed
        logger.exception("location_cases: inflection failed")
        return None
