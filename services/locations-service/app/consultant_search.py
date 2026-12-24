"""FEAT-267: retrieval of the consultant — keyword (BM25) ranking over Archive and Guide articles.

No new infrastructure: the articles (``archive_articles``, ``game_rules``; a few MB at most) are read once into an
in-process index, rebuilt only when their count / last ``updated_at`` change (one cheap query per question).
READ-ONLY: nothing here ever writes the Archive (lore admin's territory) or the Guide.

Pipeline: HTML → plain text → passages (~700 chars, paragraph-aligned) → tokens (lowercase, «ё»→«е», stop words
dropped, light Russian suffix stripping + prefix cut, so word forms meet). Articles are ranked with BM25 (title
counted ``TITLE_WEIGHT`` times); the top ``MAX_SOURCES`` within ``RELATIVE_CUTOFF`` of the best are kept, and from
each the passages that share the most (idf-weighted) query terms, in document order, inside a total budget of
``CONTEXT_BUDGET`` characters. Pure functions except :func:`get_index`.
"""

import html as _html
import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text

MAX_SOURCES = 4
RELATIVE_CUTOFF = 0.35          # an article scoring below 35 % of the best one is noise
CONTEXT_BUDGET = 7000           # characters of passages handed to the model, all sources together
PASSAGE_TARGET = 700
TITLE_WEIGHT = 3
TITLE_BONUS = 1.0          # + idf × this for every query term found in the title itself
BM25_K1 = 1.5
BM25_B = 0.75

KIND_ARCHIVE = "archive"
GUIDE_KINDS = ("technobook", "site", "roleplay")   # = game_rules.section = the /guide/:section segment
KIND_LABELS = {
    KIND_ARCHIVE: "Архив",
    "technobook": "Технобук",
    "site": "Правила сайта",
    "roleplay": "Правила ролевой",
}

STOP_WORDS = frozenset("""
а без бы был была были было быть в вам вас ваш весь во вот все всё всех вы где да даже для до его ее её если есть
еще ещё же за здесь и из или им их к как какая какие каким какой каком какую ко когда кто ли либо мне мной могу
можно мой моя мы на над надо нам нас не него нее неё нет ни них но ну о об обо он она они оно от по под при про с
сам свой со так также там тебе тебя то тоже только тут ты у уже хочу чем через что чтобы чтоб эта эти это этот я
зачем почему сколько нужно нельзя ли расскажи скажи подскажи объясни пожалуйста вообще такое такой
""".split())

# longest first; stripped once if ≥3 letters stay
_ENDINGS = sorted("""
иями ями ами ого его ому ему ыми ими ости ость ением ения ение ении ений ться тся ить ать ять еть уть ешь ет ют ут ит ат ят ть
ах ях ов ев ей ой ий ый ая яя ое ее ые ие ую юю ом ем ам ям ою ею ия ию ья ье ью ла ло ли
а я о е ы и у ю ь й
""".split(), key=len, reverse=True)
_STEM_CUT = 7

_WORD_RE = re.compile(r"[a-zа-я0-9]+")
_DROP_BLOCK_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_BREAK_TAG_RE = re.compile(r"<\s*(br|/p|/div|/li|/h[1-6]|/tr|/blockquote|/pre)\b[^>]*>", re.I)
_TAG_RE = re.compile(r"<[^>]*>")
_SENTENCE_RE = re.compile(r"(?<=[.!?…])\s+")


# --------------------------------------------------------------------------------------------------- text

def html_to_text(value: Optional[str]) -> str:
    """Article HTML → plain text with paragraph breaks (images, inline data, scripts and styles dropped)."""
    value = _DROP_BLOCK_RE.sub(" ", value or "")
    value = _BREAK_TAG_RE.sub("\n", value)
    value = _TAG_RE.sub(" ", value)
    value = _html.unescape(value).replace("\xa0", " ")
    lines = [re.sub(r"[ \t\r\f\v]+", " ", line).strip() for line in value.split("\n")]
    return "\n".join(line for line in lines if line)


def stem(word: str) -> str:
    if len(word) <= 3 or word.isdigit():
        return word
    for ending in _ENDINGS:
        if word.endswith(ending) and len(word) - len(ending) >= 3:
            word = word[: -len(ending)]
            break
    return word[:_STEM_CUT]


def tokenize(value: Optional[str]) -> List[str]:
    words = _WORD_RE.findall((value or "").lower().replace("ё", "е"))
    return [stem(w) for w in words if w not in STOP_WORDS and (len(w) > 1 or w.isdigit())]


def split_passages(plain: str, target: int = PASSAGE_TARGET) -> List[str]:
    """Paragraph-aligned chunks of about ``target`` chars; an over-long paragraph is cut at sentence ends."""
    pieces: List[str] = []
    for paragraph in plain.split("\n"):
        if len(paragraph) <= target:
            pieces.append(paragraph)
            continue
        chunk = ""
        for sentence in _SENTENCE_RE.split(paragraph):
            if chunk and len(chunk) + len(sentence) + 1 > target:
                pieces.append(chunk)
                chunk = ""
            chunk = f"{chunk} {sentence}".strip() if chunk else sentence
            while len(chunk) > target * 2:          # a «sentence» without any end mark
                pieces.append(chunk[:target])
                chunk = chunk[target:]
        if chunk:
            pieces.append(chunk)
    passages: List[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + len(piece) + 1 > target:
            passages.append(current)
            current = piece
        else:
            current = f"{current}\n{piece}" if current else piece
    if current:
        passages.append(current)
    return passages


# --------------------------------------------------------------------------------------------------- index

@dataclass
class Article:
    kind: str
    ref: str                    # archive slug / game_rules id
    title: str
    passages: List[str]
    title_terms: frozenset = frozenset()
    passage_terms: List[Dict[str, int]] = field(default_factory=list)
    terms: Dict[str, int] = field(default_factory=dict)
    length: int = 0

    @property
    def url(self) -> str:
        if self.kind == KIND_ARCHIVE:
            return f"/archive/{self.ref}"
        return f"/guide/{self.kind}/{self.ref}"

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)


def _counts(tokens: Sequence[str]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for t in tokens:
        out[t] = out.get(t, 0) + 1
    return out


def make_article(kind: str, ref, title: str, content_html: Optional[str]) -> Article:
    plain = html_to_text(content_html)
    passages = split_passages(plain) if plain else []
    passage_terms = [_counts(tokenize(p)) for p in passages]
    title_tokens = tokenize(title)
    terms = _counts(title_tokens * TITLE_WEIGHT)
    for pt in passage_terms:
        for t, n in pt.items():
            terms[t] = terms.get(t, 0) + n
    return Article(kind=kind, ref=str(ref), title=(title or "").strip(), passages=passages,
                   title_terms=frozenset(title_tokens), passage_terms=passage_terms, terms=terms, length=sum(terms.values()))


class Index:
    def __init__(self, articles: List[Article]):
        self.articles = articles
        self.df: Dict[str, int] = {}
        for a in articles:
            for t in a.terms:
                self.df[t] = self.df.get(t, 0) + 1
        self.avg_len = (sum(a.length for a in articles) / len(articles)) if articles else 0.0

    def idf(self, term: str) -> float:
        n, df = len(self.articles), self.df.get(term, 0)
        return math.log(1 + (n - df + 0.5) / (df + 0.5))

    def bm25(self, article: Article, query: Sequence[str]) -> float:
        score = 0.0
        norm = BM25_K1 * (1 - BM25_B + BM25_B * (article.length / self.avg_len if self.avg_len else 1))
        for term in query:
            tf = article.terms.get(term, 0)
            if tf:
                score += self.idf(term) * tf * (BM25_K1 + 1) / (tf + norm)
            if term in article.title_terms:
                score += self.idf(term) * TITLE_BONUS
        return score


@dataclass
class Source:
    number: int
    kind: str
    title: str
    url: str
    label: str
    text: str
    score: float


def search(index: Index, question: str, *, max_sources: int = MAX_SOURCES,
           budget: int = CONTEXT_BUDGET) -> List[Source]:
    """The best articles for ``question`` with their most relevant passages (empty = nothing matches)."""
    query = list(dict.fromkeys(tokenize(question)))      # unique, order kept
    if not query or not index.articles:
        return []
    scored = [(index.bm25(a, query), i, a) for i, a in enumerate(index.articles)]
    scored = [s for s in scored if s[0] > 0]
    if not scored:
        return []
    scored.sort(key=lambda s: (-s[0], s[1]))
    best = scored[0][0]
    picked = [s for s in scored if s[0] >= best * RELATIVE_CUTOFF][:max_sources]
    share = budget // len(picked)
    sources: List[Source] = []
    for number, (score, _, article) in enumerate(picked, start=1):
        sources.append(Source(number=number, kind=article.kind, title=article.title, url=article.url,
                              label=article.label, text=_best_passages(index, article, query, share),
                              score=round(score, 4)))
    return sources


def _best_passages(index: Index, article: Article, query: Sequence[str], share: int) -> str:
    if not article.passages:
        return ""
    weights = []
    for i, terms in enumerate(article.passage_terms):
        w = sum(index.idf(t) * (1 + math.log(terms[t])) for t in query if terms.get(t))
        weights.append((w, i))
    ranked = sorted(weights, key=lambda x: (-x[0], x[1]))
    if ranked[0][0] <= 0:                     # only the title matched → the article's opening
        ranked = [(0.0, 0)]
    chosen: List[int] = []
    used = 0
    for w, i in ranked:
        if chosen and w <= 0:
            break
        size = len(article.passages[i])
        if chosen and used + size > share:
            continue
        chosen.append(i)
        used += size
        if used >= share:
            break
    for i in sorted(chosen):                  # budget left → the passages right after the chosen ones
        nxt = i + 1
        while nxt < len(article.passages) and nxt not in chosen and used + len(article.passages[nxt]) <= share:
            chosen.append(nxt)
            used += len(article.passages[nxt])
            nxt += 1
    parts = [article.passages[i] for i in sorted(chosen)]
    joined = "\n…\n".join(parts)
    return joined if len(joined) <= share else joined[: share - 1].rstrip() + "…"


# --------------------------------------------------------------------------------------------------- loading

SQL_SIGNATURE = text(
    "SELECT (SELECT COUNT(*) FROM archive_articles), (SELECT MAX(updated_at) FROM archive_articles), "
    "(SELECT COUNT(*) FROM game_rules), (SELECT MAX(updated_at) FROM game_rules)"
)
SQL_ARCHIVE = text("SELECT slug, title, content FROM archive_articles ORDER BY id")
SQL_GUIDE = text("SELECT id, section, title, content FROM game_rules ORDER BY id")

_cache: Tuple[Optional[tuple], Optional[Index]] = (None, None)


async def get_index(session) -> Index:
    """The cached index, rebuilt when the articles changed (count or last edit of either table)."""
    global _cache
    signature = tuple(str(v) for v in (await session.execute(SQL_SIGNATURE)).one())
    if _cache[0] == signature and _cache[1] is not None:
        return _cache[1]
    articles: List[Article] = []
    for slug, title, content in (await session.execute(SQL_ARCHIVE)).all():
        articles.append(make_article(KIND_ARCHIVE, slug, title, content))
    for rule_id, section, title, content in (await session.execute(SQL_GUIDE)).all():
        if section in GUIDE_KINDS:
            articles.append(make_article(section, rule_id, title, content))
    index = Index(articles)
    _cache = (signature, index)
    return index


def reset_cache() -> None:
    global _cache
    _cache = (None, None)
