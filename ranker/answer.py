"""
The IRIS assistant: answers a question with sentences taken from the crawled pages.

    from ranker.answer import answer
    reply = answer(connection, "What is an inverted index?")
    # {"kind": "answer", "sentences": [{"text", "title", "url", "site", "page_id"}, ...], "pages": [...]}

It is extractive question answering built on the search engine itself, with no outside AI service:

1. Find the pages. The question's words go through the same preprocess() as the index (stop words such as
   "what", "is", "how" are dropped, the rest is stemmed). Unlike the search page, a page does not need every
   word of a question: it needs most of them (MIN_COVERAGE of the words the index knows). Pages are sorted by how
   many question words they contain, then by the normal IRIS score (cosine + title bonus + formatting bonus).
2. Cut the best pages into sentences.
3. Score every sentence: the share of the question's IDF weight it contains, plus a little for coming from a
   better page, from early in the page, and for looking like a definition when the question asks "what is ...".
4. Return the best sentences (at most MAX_PER_PAGE from one page, no near-duplicates), each with its page.

Every sentence is copied from a real page, so the assistant never writes anything the crawled pages do not say.
"""

import math
import re
from collections import Counter

from preprocessing.preprocess import preprocess
from ranker.explain import final_score, is_navigation_page, title_share, url_share

TOP_PAGES = 5  # pages read for sentences
MAX_SENTENCES = 3  # sentences in one answer
MAX_PER_PAGE = 2  # from one page at most
MIN_COVERAGE = 0.6  # share of the known question words a page must contain
MIN_SENTENCE_SHARE = 0.5  # share of the question's IDF weight a sentence must contain
TEXT_LIMIT = 40000  # characters read from each page
MIN_CHARS, MAX_CHARS = 40, 420

_PAGES_SQL = """
WITH q(term, qtf) AS (SELECT * FROM unnest(%(terms)s::text[], %(qtfs)s::int[])),
     n AS (SELECT count(*)::float8 AS n FROM pages),
     qt AS (SELECT t.id, t.term, q.qtf, ln(1 + n.n / t.doc_freq) AS idf
            FROM q JOIN terms AS t ON t.term = q.term CROSS JOIN n
            WHERE t.doc_freq > 0),
     qn AS (SELECT sqrt(sum((qtf * idf) ^ 2)) AS norm FROM qt),
     sc AS (SELECT p.page_id, sum(p.tf * qt.idf * qt.idf * qt.qtf) AS dot, count(*) AS hits,
                   count(*) FILTER (WHERE p.emph > 0) AS emph_hits
            FROM qt JOIN postings AS p ON p.term_id = qt.id
            GROUP BY p.page_id
            HAVING count(*) >= %(min_hits)s)
SELECT sc.page_id, sc.dot / (pn.norm * qn.norm) AS cosine, sc.hits, sc.emph_hits,
       pg.title, pg.url, pg.site
FROM sc
JOIN page_norms AS pn ON pn.page_id = sc.page_id
JOIN pages AS pg ON pg.id = sc.page_id
CROSS JOIN qn
WHERE pn.norm > 0 AND qn.norm > 0
"""

_IDF_SQL = """
SELECT t.term, ln(1 + (SELECT count(*)::float8 FROM pages) / t.doc_freq)
FROM terms AS t WHERE t.term = ANY(%s) AND t.doc_freq > 0
"""

_TEXT_SQL = "SELECT id, substring(text FROM 1 FOR %s) FROM pages WHERE id = ANY(%s)"

_GREETINGS = {
    "hi",
    "hello",
    "hey",
    "hiya",
    "salam",
    "selam",
    "merhaba",
    "thanks",
    "thank you",
    "thank",
    "ok",
    "okay",
    "good morning",
    "good evening",
    "مرحبا",
    "السلام عليكم",
    "سلام",
    "اهلا",
    "أهلا",
    "شكرا",
    "شكراً",
}
_DEFINITION_QUESTION = re.compile(
    r"^\s*(what\s+(is|are|does)|define|definition|meaning\s+of|who\s+(is|are))\b", re.IGNORECASE
)
# "X is a/an/the ...", "X refers to ...", "X means ...": a definition, not "X is filled via ..."
_DEFINITION_VERB = re.compile(
    r"\b((is|are|was)\s+(a|an|the|one|any)|refers?\s+to|means|is\s+defined\s+as|"
    r"(is|are)\s+called)\b",
    re.IGNORECASE,
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])")


def is_greeting(question):
    words = re.sub(r"[^\w\s]", " ", (question or "").lower()).split()
    return bool(words) and " ".join(words) in _GREETINGS


def sentences_of(text):
    """The text cut into sentences. Crawled text keeps the page's line breaks, often in the middle of a sentence:
    a line is joined to the next one when it does not end a sentence (. ! ?) and the next line starts in lower case."""
    blocks, current = [], ""
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            if current:
                blocks.append(current)
            current = ""
            continue
        if current and not current.endswith((".", "!", "?")) and (line[0].islower() or line[0] in ",;)"):
            current += " " + line
        else:
            if current:
                blocks.append(current)
            current = line
    if current:
        blocks.append(current)
    found = []
    for block in blocks:
        for sentence in _SENTENCE_END.split(re.sub(r"\s+", " ", block)):
            sentence = sentence.strip()
            if MIN_CHARS <= len(sentence) <= MAX_CHARS and len(sentence.split()) >= 6:
                found.append(sentence)
    return found


def _sentence_score(sentence, terms, idf, wants_definition, *, words=None, total_weight=None):
    """(share of the question's IDF weight in the sentence, bonus for a definition) or None if too little."""
    if words is None:
        words = set(preprocess(sentence))
    total = total_weight if total_weight is not None else (sum(idf.get(term, 0) for term in terms) or 1.0)
    share = sum(idf.get(term, 0) for term in terms if term in words) / total
    if share < MIN_SENTENCE_SHARE:
        return None
    definition = 0.0
    if wants_definition:
        verb = _DEFINITION_VERB.search(sentence)
        subject = sentence[: verb.start()] if verb else ""
        if verb and len(subject.split()) <= 8:  # "The inverted index is ..." answers "what is an inverted index"
            before = set(preprocess(subject))
            if all(term in before for term in terms):
                definition = 0.15
    return share, definition


def _similar_terms(left, right):
    """Whether two preprocessed sentence term sets are near duplicates."""
    return bool(left and right) and len(left & right) / len(left | right) > 0.7


def _similar(a, b):
    """Public/internal compatibility wrapper for sentence similarity."""
    return _similar_terms(set(preprocess(a)), set(preprocess(b)))


def find_pages(cursor, terms, site=None, sites=None):
    """[(page_id, title, url, site, relevance 0..1)], best first, for a question's terms (Counter)."""
    cursor.execute(_IDF_SQL, (list(terms),))
    idf = dict(cursor.fetchall())
    known = [term for term in terms if term in idf]
    if not known:
        return [], idf
    min_hits = max(1, math.ceil(MIN_COVERAGE * len(known)))
    cursor.execute(_PAGES_SQL, {"terms": known, "qtfs": [terms[t] for t in known], "min_hits": min_hits})
    scored = []
    for page_id, cosine, hits, emph_hits, title, url, page_site in cursor.fetchall():
        if (site and page_site != site) or (sites is not None and page_site not in sites):
            continue
        score = final_score(
            cosine,
            title_share(terms, title),
            emph_hits / len(known),
            is_navigation_page(url, title),
            url_share(terms, url),
        )
        scored.append((-hits, -score, page_id, title, url, page_site, score))
    scored.sort()
    best = scored[:TOP_PAGES]
    top = best[0][6] if best and best[0][6] > 0 else 1.0
    return [
        (page_id, title or url, url, page_site, score / top) for _, _, page_id, title, url, page_site, score in best
    ], idf


def answer(connection, question, site=None, sites=None):
    """The assistant's reply to one question (see the module notes)."""
    question = (question or "").strip()[:300]
    if is_greeting(question):
        return {"kind": "greeting", "sentences": [], "pages": []}
    terms = Counter(preprocess(question))
    if not terms:
        return {"kind": "none", "sentences": [], "pages": []}

    with connection.cursor() as cursor:
        pages, idf = find_pages(cursor, terms, site, sites)
        if not pages:
            return {"kind": "none", "sentences": [], "pages": []}
        cursor.execute(_TEXT_SQL, (TEXT_LIMIT, [page[0] for page in pages]))
        texts = dict(cursor.fetchall())

    known = [term for term in terms if term in idf]
    wants_definition = bool(_DEFINITION_QUESTION.search(question))
    candidates = []
    total_weight = sum(idf.get(term, 0) for term in known) or 1.0
    for page_id, title, url, page_site, relevance in pages:
        found = sentences_of(texts.get(page_id, ""))
        for position, sentence in enumerate(found):
            words = set(preprocess(sentence))
            scored = _sentence_score(sentence, known, idf, wants_definition, words=words, total_weight=total_weight)
            if scored is None:
                continue
            share, definition = scored
            early = 0.05 * (1 - position / max(len(found), 1))
            ends_well = 0.03 if sentence.endswith((".", "!", "?")) else 0.0
            score = share + 0.3 * relevance + definition + early + ends_well
            candidates.append((score, sentence, page_id, title, url, page_site, words))

    candidates.sort(key=lambda row: (-row[0], row[2]))
    chosen, per_page, chosen_terms = [], Counter(), []
    for score, sentence, page_id, title, url, page_site, words in candidates:
        if per_page[page_id] >= MAX_PER_PAGE or any(_similar_terms(words, previous) for previous in chosen_terms):
            continue
        chosen.append(
            {
                "text": sentence,
                "title": title,
                "url": url,
                "site": page_site,
                "page_id": page_id,
                "score": round(score, 4),
            }
        )
        chosen_terms.append(words)
        per_page[page_id] += 1
        if len(chosen) == MAX_SENTENCES:
            break

    page_list = [{"page_id": p, "title": t, "url": u, "site": s} for p, t, u, s, _ in pages]
    return {"kind": "answer" if chosen else "none", "sentences": chosen, "pages": page_list}
