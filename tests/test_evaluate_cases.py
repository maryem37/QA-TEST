import pytest

from pipeline.evaluate_cases import (
    human_review_metrics,
    mean_semantic_cosine,
    similarity_scores,
)


def test_similarity_scores_are_maximum_for_identical_text():
    scores = similarity_scores(
        ["chambre accessible vérifier prix et type de chambre"],
        ["chambre accessible vérifier prix et type de chambre"],
    )

    assert scores["bleu1"] == pytest.approx(100)
    assert scores["bleu4"] == pytest.approx(100)
    assert scores["rouge1_f1"] == pytest.approx(100)
    assert scores["rouge2_f1"] == pytest.approx(100)
    assert scores["rougeL_f1"] == pytest.approx(100)
    assert scores["chrf"] == pytest.approx(100)
    assert scores["exact_match"] == pytest.approx(100)


def test_similarity_scores_reject_empty_or_unpaired_inputs():
    with pytest.raises(ValueError, match="non-empty and have equal length"):
        similarity_scores([], [])

    with pytest.raises(ValueError, match="non-empty and have equal length"):
        similarity_scores(["candidate"], ["reference", "extra"])


def test_human_acceptance_rate_counts_accepted_and_minor_edits(tmp_path):
    review_file = tmp_path / "human_acceptance.csv"
    review_file.write_text(
        "case_id,decision\n"
        "TC-001-01,accepted\n"
        "TC-001-02,minor_edit\n"
        "TC-001-03,major_edit\n"
        "TC-001-04,pending\n",
        encoding="utf-8",
    )

    metrics = human_review_metrics(
        review_file,
        {"TC-001-01", "TC-001-02", "TC-001-03", "TC-001-04"},
    )

    assert metrics["reviewed"] == 3
    assert metrics["pending"] == 1
    assert metrics["accepted_without_major_edits"] == 2
    assert metrics["acceptance_rate"] == pytest.approx(200 / 3)


def test_semantic_similarity_uses_local_embedding_endpoint(monkeypatch):
    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {"embeddings": [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0], [1.0, 0.0]]}

    class FakeSession:
        trust_env = True

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            pass

        def post(self, url, json, timeout):
            assert self.trust_env is False
            assert url == "http://localhost:11434/api/embed"
            assert json == {
                "model": "bge-m3",
                "input": ["candidate-a", "candidate-b", "reference-a", "reference-b"],
            }
            assert timeout == 180
            return FakeResponse()

    monkeypatch.setattr("pipeline.evaluate_cases.requests.Session", FakeSession)

    score = mean_semantic_cosine(
        ["candidate-a", "candidate-b"],
        ["reference-a", "reference-b"],
        "bge-m3",
        "http://localhost:11434",
    )

    assert score == pytest.approx(0.5)


def test_semantic_similarity_rejects_non_local_endpoint():
    with pytest.raises(ValueError, match="only supports a local Ollama endpoint"):
        mean_semantic_cosine(["candidate"], ["reference"], "bge-m3", "https://example.com")
