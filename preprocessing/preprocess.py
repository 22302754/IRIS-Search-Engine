import re
import unicodedata
from functools import lru_cache

from nltk.stem import PorterStemmer

_STOP_WORDS = frozenset(
    """
    a about above after again against all am an and any are aren't as at be because been
    before being below between both but by can can't cannot could couldn't did didn't do
    does doesn't doing don't down during each few for from further had hadn't has hasn't
    have haven't having he he'd he'll he's her here here's hers herself him himself his
    how how's i i'd i'll i'm i've if in into is isn't it it's its itself let's me more
    most mustn't my myself no nor not of off on once only or other ought our ours
    ourselves out over own same shan't she she'd she'll she's should shouldn't so some
    such than that that's the their theirs them themselves then there there's these they
    they'd they'll they're they've this those through to too under until up very was
    wasn't we we'd we'll we're we've were weren't what what's when when's where where's
    which while who who's whom why why's with won't would wouldn't you you'd you'll
    you're you've your yours yourself yourselves
    """.split()
)
_TOKEN_PATTERN = re.compile(r"[a-z]+")
_STEMMER = PorterStemmer()


def _fold_accents(text):
    """Turkish and other accented letters -> plain a-z, so "Yırtıcı" is indexed and searched as "yirtici".

    Without this, the [a-z]+ tokenizer would cut such words into pieces ("y", "rt", "c")."""
    if text.isascii():                    # most pages: nothing to fold (saves a pass over every character)
        return text
    text = text.replace("ı", "i").replace("İ", "I")
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))


@lru_cache(maxsize=200_000)
def _stem(token):
    """Porter stem of one word, remembered: a website repeats the same few thousand words again and again, and the
    Porter stemmer (pure Python) was most of the indexing time. Same results, about 20 times faster."""
    return _STEMMER.stem(token)


def preprocess(text):
    """Lowercase, tokenize, remove stop words, and Porter-stem English text."""
    if not text:
        return []

    tokens = _TOKEN_PATTERN.findall(_fold_accents(text).lower())
    return [
        _stem(token)
        for token in tokens
        if token not in _STOP_WORDS
    ]
