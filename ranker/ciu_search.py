"""Hybrid search for the small, curated CIU campus catalog."""

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass


_WORDS = re.compile(r"[^\W_]+")
_STOP_WORDS = frozenset(
    "a an and are as at be by can do does for from how i in is it me my of on or please "
    "the to was what when where which who with you your ile ve bir icin nasil nerede "
    "في من الى على او عن هل كيف اين متى ما ماذا هذا هذه".split()
)


@dataclass(frozen=True)
class CampusHit:
    document: dict
    match: str


@dataclass(frozen=True)
class CampusSearchResult:
    hits: list[CampusHit]
    correction: str | None
    semantic_backend: str


def _words(text):
    folded = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    folded = "".join(
        char for char in folded
        if char != "ـ" and not unicodedata.category(char).startswith("M")
    )
    return tuple(_WORDS.findall(folded))


def _keywords(words):
    return Counter(word for word in words if word not in _STOP_WORDS)


def _norm(vector):
    return math.sqrt(sum(weight * weight for weight in vector))


def _cosine(left, right):
    norm = _norm(left) * _norm(right)
    if not norm:
        return 0.0
    return sum(a * b for a, b in zip(left, right)) / norm


def _one_edit(word, target):
    if len(word) == len(target):
        mismatches = [i for i, (left, right) in enumerate(zip(word, target)) if left != right]
        if len(mismatches) == 1:
            return True
        if len(mismatches) == 2:
            first, second = mismatches
            return second == first + 1 and word[first] == target[second] and word[second] == target[first]
        return False
    if len(word) > len(target):
        word, target = target, word
    if len(target) != len(word) + 1:
        return False
    i = next((i for i, (left, right) in enumerate(zip(word, target)) if left != right), len(word))
    return word[i:] == target[i + 1:]


class CampusIndex:
    """Combine word overlap with vectors of curated multilingual concepts."""

    def __init__(self, documents, concepts):
        self._documents = {document["id"]: document for document in documents}
        self._concepts = {
            key: {words for phrase in phrases if (words := _words(phrase))}
            for key, phrases in concepts.items()
        }
        self._phrase_lengths = {len(phrase) for phrases in self._concepts.values() for phrase in phrases}
        self._aliases = {}
        self._semantic = {}
        frequencies = {}
        document_frequency = Counter()
        for document_id, document in self._documents.items():
            titles = [document["title"], *document.get("aliases", ())]
            aliases = {_words(title) for title in titles}
            self._aliases[document_id] = aliases - {()}
            terms = _keywords(_words(" ".join([*titles, document.get("summary", "")])))
            frequencies[document_id] = terms
            document_frequency.update(terms.keys())
            keys = set(document.get("concepts", ()))
            vector = tuple(float(key in keys) for key in self._concepts)
            if any(vector):
                self._semantic[document_id] = vector

        self._idf = {
            term: math.log((len(self._documents) + 1) / (count + 1)) + 1
            for term, count in document_frequency.items()
        }
        self._lexical = {document_id: self._tfidf(terms) for document_id, terms in frequencies.items()}
        self._spelling_candidates = {
            alias[0]
            for aliases in self._aliases.values() for alias in aliases
            if len(alias) == 1 and re.fullmatch(r"[a-z]{5,24}", alias[0])
        }

    def _tfidf(self, frequencies):
        weights = {
            term: (1 + math.log(count)) * self._idf[term]
            for term, count in frequencies.items() if term in self._idf
        }
        norm = _norm(weights.values())
        return {term: weight / norm for term, weight in weights.items()}

    def _concept_vector(self, words):
        query_phrases = {
            words[i:i + length]
            for length in self._phrase_lengths
            for i in range(len(words) - length + 1)
        }
        return tuple(float(bool(query_phrases & phrases)) for phrases in self._concepts.values())

    def _semantic_scores(self, vector, similarity_backend):
        if not any(vector) or not self._semantic:
            return {}, "local"
        if similarity_backend is not None:
            try:
                scores = similarity_backend(vector, dict(self._semantic))
                if scores is not None:
                    scores = {document_id: float(scores[document_id]) for document_id in self._semantic}
                    if all(math.isfinite(score) and -1e-6 <= score <= 1 + 1e-6 for score in scores.values()):
                        return {key: max(0.0, min(1.0, score)) for key, score in scores.items()}, "pgvector"
            except Exception:
                # The optional database scorer can be offline or lack the vector extension.
                pass
        return {document_id: _cosine(vector, value) for document_id, value in self._semantic.items()}, "local"

    def _search(self, words, similarity_backend):
        lexical_query = self._tfidf(_keywords(words))
        semantic, backend = self._semantic_scores(self._concept_vector(words), similarity_backend)
        ranked = []
        for document_id, document in self._documents.items():
            direct = words in self._aliases[document_id]
            keyword_score = sum(
                weight * self._lexical[document_id].get(term, 0)
                for term, weight in lexical_query.items()
            )
            concept_score = semantic.get(document_id, 0)
            if direct:
                match = "direct"
            elif keyword_score and concept_score:
                match = "hybrid"
            elif keyword_score:
                match = "keyword"
            elif concept_score:
                match = "concept"
            else:
                continue
            score = 0.45 * keyword_score + 0.55 * concept_score
            order = (not direct, -score, _words(document["title"]), str(document_id))
            ranked.append((order, CampusHit(document, match)))
        ranked.sort(key=lambda result: result[0])
        return [hit for _, hit in ranked], backend

    def search(self, query, similarity_backend=None):
        """Return ranked hits and a spelling suggestion when one close alias is unambiguous."""
        words = _words(query)
        hits, backend = self._search(words, similarity_backend)
        correction = None
        if not hits and len(words) == 1 and re.fullmatch(r"[a-z]{5,24}", words[0]):
            candidates = [alias for alias in self._spelling_candidates if _one_edit(words[0], alias)]
            if len(candidates) == 1:
                correction = candidates[0]
                hits, backend = self._search((correction,), similarity_backend)
        return CampusSearchResult(hits, correction, backend)

    def suggest(self, typed, limit):
        """Complete a title or a multilingual alias and return its searchable display title."""
        words = _words(typed)
        prefix = " ".join(words)
        if len(prefix) < 2:
            return []

        matches = []
        for document_id, aliases in self._aliases.items():
            title = self._documents[document_id]["title"]
            if words in aliases:
                priority = 0
            elif any(" ".join(alias).startswith(prefix) for alias in aliases):
                priority = 1
            elif f" {prefix}" in " ".join(_words(title)):
                priority = 2
            else:
                continue
            matches.append((priority, len(title), title))
        return [title for _, _, title in sorted(matches)[:limit]]


def pgvector_scores(connection, query_vector, document_vectors):
    """Calculate catalog cosine similarities with a read-only pgvector query."""
    if not document_vectors:
        return {}

    def literal(vector):
        return "[" + ",".join(str(float(value)) for value in vector) + "]"

    document_ids = list(document_vectors)
    vectors = [literal(document_vectors[document_id]) for document_id in document_ids]
    with connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT item.ordinality, 1 - (item.embedding::vector <=> search_query.embedding)
            FROM unnest(%s::text[]) WITH ORDINALITY AS item(embedding, ordinality)
            CROSS JOIN (SELECT %s::vector AS embedding) AS search_query
            """,
            (vectors, literal(query_vector)),
        )
        return {document_ids[ordinality - 1]: float(score) for ordinality, score in cursor.fetchall()}
