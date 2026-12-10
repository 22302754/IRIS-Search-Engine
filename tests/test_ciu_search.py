from unittest.mock import MagicMock

import pytest

from ranker.ciu_search import CampusIndex, pgvector_scores


@pytest.fixture
def campus():
    documents = [
        {
            "id": "moodle",
            "title": "CIU Learning Platform",
            "summary": "Online classes and assignment submissions.",
            "aliases": ["Moodle"],
            "concepts": ["learning"],
        },
        {
            "id": "calendar",
            "title": "Academic Calendar",
            "summary": "Semester dates, holidays, and exam periods.",
            "aliases": ["التقويم الأكاديمي", "Akademik Takvim"],
            "concepts": ["schedule"],
        },
        {
            "id": "sis",
            "title": "Student Information System",
            "summary": "Registration and grades for university students.",
            "aliases": ["SIS", "Öğrenci Portalı"],
            "concepts": ["student_records"],
        },
        {
            "id": "tuition",
            "title": "Tuition Information",
            "summary": "Fee payment options for university students.",
            "aliases": [],
            "concepts": [],
        },
    ]
    concepts = {
        "learning": ["lecture notes", "online coursework", "ders notları", "مواد المحاضرات"],
        "schedule": ["term timetable"],
        "student_records": ["student records"],
    }
    return CampusIndex(documents, concepts)


def hits(result):
    return [(hit.document["id"], hit.match) for hit in result.hits]


@pytest.mark.parametrize(
    ("query", "expected_id"),
    [
        ("  mOoDLe  ", "moodle"),
        ("academic    calendar", "calendar"),
        ("التَّقْوِيم الأَكَادِيمِيّ", "calendar"),
        ("  ÖĞRENCİ PORTALI ", "sis"),
        ("ogrencı portali", "sis"),
    ],
)
def test_normalized_aliases_are_ranked_first(campus, query, expected_id):
    result = campus.search(query)
    assert hits(result)[0] == (expected_id, "direct")
    assert result.correction is None


@pytest.mark.parametrize("query", ["Where can I see lecture notes?", "DERS NOTLARI", "مَوَادُّ المُحَاضَرَات"])
def test_multilingual_concept_search_without_shared_keywords(campus, query):
    assert hits(campus.search(query)) == [("moodle", "concept")]


def test_scores_lexical_and_hybrid_matches(campus):
    assert hits(campus.search("semester dates")) == [("calendar", "keyword")]
    assert hits(campus.search("online coursework")) == [("moodle", "hybrid")]


def test_lexical_ranking_prefers_more_informative_shared_terms():
    documents = [
        {"id": "first", "title": "One", "summary": "Campus classroom", "aliases": [], "concepts": []},
        {"id": "second", "title": "Two", "summary": "Campus observatory", "aliases": [], "concepts": []},
        {"id": "third", "title": "Three", "summary": "Campus", "aliases": [], "concepts": []},
    ]
    campus = CampusIndex(documents, {})
    assert hits(campus.search("campus observatory"))[0] == ("second", "keyword")


def test_spelling_correction_suggests_unambiguous_single_token(campus):
    result = campus.search("modle")
    assert result.correction == "moodle"
    assert hits(result) == [("moodle", "direct")]


def test_unknown_query_has_no_hits_or_forced_acronym_correction(campus):
    assert campus.search("orbiting zebras").hits == []
    assert campus.search("sii").correction is None
    assert campus.search("how is the").hits == []


def test_ambiguous_typo_is_left_uncorrected():
    documents = [
        {"id": word, "title": word, "summary": "", "aliases": [], "concepts": []}
        for word in ("Moodle", "Noodle")
    ]
    result = CampusIndex(documents, {}).search("doodle")
    assert result.correction is None
    assert result.hits == []


def test_pgvector_scores_are_used_when_the_backend_reports_all_vectors(campus):
    backend = MagicMock(return_value={"moodle": 1.0, "calendar": 0.0, "sis": 0.0})
    result = campus.search("lecture notes", backend)
    assert result.semantic_backend == "pgvector"
    assert hits(result) == [("moodle", "concept")]
    vector, document_vectors = backend.call_args.args
    assert vector == (1.0, 0.0, 0.0)
    assert set(document_vectors) == {"moodle", "calendar", "sis"}


@pytest.mark.parametrize(
    "backend",
    [
        MagicMock(return_value=None),
        MagicMock(return_value={}),
        MagicMock(return_value={"moodle": float("nan"), "calendar": 0, "sis": 0}),
        MagicMock(side_effect=RuntimeError("database unavailable")),
    ],
)
def test_pgvector_failure_keeps_the_local_concept_results(campus, backend):
    result = campus.search("lecture notes", backend)
    assert result.semantic_backend == "local"
    assert hits(result) == [("moodle", "concept")]


def test_pgvector_uses_only_bound_vectors_and_preserves_catalog_ids():
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [(2, 0.25), (1, 0.75)]

    scores = pgvector_scores(connection, (1, 0), {"first": (1, 1), 23: (0, 1)})

    assert scores == {"first": 0.75, 23: 0.25}
    sql, parameters = cursor.execute.call_args.args
    assert sql.strip().startswith("SELECT")
    assert "<=>" in sql
    assert sql.count("%s") == 2
    assert parameters == (["[1.0,1.0]", "[0.0,1.0]"], "[1.0,0.0]")
