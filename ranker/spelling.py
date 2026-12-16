"""
IRIS - "Did you mean ...?": spelling correction from the words that are really in the index.

    from ranker.spelling import did_you_mean
    did_you_mean(cursor, "invertd indx")      # -> "inverted index" (if those words are in the indexed pages)

For every query word whose stem is not in the index (`terms`):
  1. candidates = index terms that start with the same letter and have about the same length
     (one range scan on the unique index of terms.term);
  2. the closest one by edit distance (Damerau-Levenshtein: insert, delete, change or swap two letters), at most
     1 edit for short words and 2 for longer ones; ties go to the term in more pages (doc_freq);
  3. the index keeps stems ("invert"), so the word shown is a real word with that stem, read from a page that
     contains it ("inverted").
Nothing is suggested when every word is already in the index.
"""
import re

from preprocessing.preprocess import preprocess

MAX_CANDIDATES = 20000


def edit_distance(a, b, limit=3):
    """Damerau-Levenshtein distance (optimal string alignment); stops early above `limit`."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous2, previous = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                current[j] = min(current[j], previous2[j - 2] + 1)
        if min(current) > limit:
            return limit + 1
        previous2, previous = previous, current
    return previous[-1]


def _allowed(word):
    return 1 if len(word) <= 4 else 2


def _closest_term(cursor, stem):
    first = stem[0]
    cursor.execute("SELECT term, doc_freq FROM terms WHERE term >= %s AND term < %s "
                   "AND length(term) BETWEEN %s AND %s LIMIT %s",
                   (first, chr(ord(first) + 1), max(1, len(stem) - 2), len(stem) + 2, MAX_CANDIDATES))
    best = None
    for term, doc_freq in cursor.fetchall():
        distance = edit_distance(stem, term, _allowed(stem))
        if distance <= _allowed(stem):
            key = (distance, -doc_freq, term)
            if best is None or key < best[0]:
                best = (key, term)
    return best[1] if best else None


def _surface_word(cursor, stem):
    """A real word from the indexed pages whose stem is `stem` ("invert" -> "inverted")."""
    prefix = stem[:-1] if len(stem) > 3 else stem
    cursor.execute(
        "SELECT lower(m[1]) FROM (SELECT p.text FROM postings AS po JOIN terms AS t ON t.id = po.term_id "
        "JOIN pages AS p ON p.id = po.page_id WHERE t.term = %s ORDER BY po.tf DESC LIMIT 3) AS sample, "
        "regexp_matches(sample.text, %s, 'gi') AS m LIMIT 200",
        (stem, r"\m(" + re.escape(prefix) + r"[[:alpha:]]*)"))
    counts = {}
    for (word,) in cursor.fetchall():
        if preprocess(word) == [stem]:
            counts[word] = counts.get(word, 0) + 1
    if not counts:
        return stem
    return max(sorted(counts), key=lambda word: counts[word])


def did_you_mean(cursor, query):
    """The corrected query, or None when there is nothing to correct."""
    words = re.findall(r"[^\W_]+", (query or "").lower())
    if not words or len(words) > 10:
        return None
    stems = {word: preprocess(word) for word in words}
    known_stems = [s[0] for s in stems.values() if len(s) == 1]
    if not known_stems:
        return None
    cursor.execute("SELECT term FROM terms WHERE term = ANY(%s)", (known_stems,))
    in_index = {row[0] for row in cursor.fetchall()}

    corrected, changed = [], False
    for word in words:
        stem = stems[word]
        if len(stem) != 1 or stem[0] in in_index or len(word) < 3 or word.isdigit():
            corrected.append(word)                       # stop word, number, or already in the index
            continue
        term = _closest_term(cursor, stem[0])
        if term is None:
            corrected.append(word)
            continue
        corrected.append(_surface_word(cursor, term))
        changed = True
    return " ".join(corrected) if changed else None
