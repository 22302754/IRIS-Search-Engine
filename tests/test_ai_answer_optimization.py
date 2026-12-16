"""Regression tests for cached sentence terms in the extractive assistant."""

from ranker.answer import _sentence_score, _similar, _similar_terms
from preprocessing.preprocess import preprocess


def test_similarity_of_preprocessed_terms_matches_original_sentence_similarity():
    samples = [
        ("The inverted index maps terms to pages.", "An inverted index maps a term to pages."),
        ("A crawler visits linked web pages.", "A search engine ranks web pages."),
        ("Searching for information is useful.", "Searching for information is useful."),
        ("the and of", "the and of"),
    ]
    for left, right in samples:
        assert _similar_terms(set(preprocess(left)), set(preprocess(right))) == _similar(left, right)


def test_cached_sentence_words_keep_the_same_weight_and_definition_bonus():
    sentence = "An inverted index is a data structure that maps every term to documents."
    terms = ["invert", "index", "document"]
    idf = {"invert": 1.1, "index": 0.8, "document": 0.7}
    expected = _sentence_score(sentence, terms, idf, True)
    cached = _sentence_score(sentence, terms, idf, True,
                             words=set(preprocess(sentence)),
                             total_weight=sum(idf[t] for t in terms))
    assert cached == expected


def test_cached_terms_are_not_mutated_by_similarity():
    first = set(preprocess("inverted index search engine"))
    second = set(preprocess("inverted index web crawler"))
    first_copy, second_copy = first.copy(), second.copy()
    _similar_terms(first, second)
    assert first == first_copy and second == second_copy
