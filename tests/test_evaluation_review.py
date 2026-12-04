"""Offline checks of the evaluation data, metrics and reporting."""

import json
import math
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from evaluation import eval as evaluation


def test_evaluation_dataset_is_valid():
    questions = evaluation.load_tests()
    assert len(questions) == 150
    assert all(q.question.strip() and q.reference_answer.strip() and q.category.strip() for q in questions)
    assert all(all(keyword.strip() for keyword in q.keywords) for q in questions)


def test_retrieval_metrics_measure_rank():
    texts = ["irrelevant", "ACME was founded in 2015", "Acme grew"]
    assert evaluation.reciprocal_rank("acme", texts) == 0.5
    assert evaluation.reciprocal_rank("missing", texts) == 0
    expected = (1 / math.log2(3) + 1 / math.log2(4)) / (1 + 1 / math.log2(3))
    assert evaluation.ndcg("acme", texts) == pytest.approx(expected)
    assert evaluation.ndcg("acme", [texts[1], texts[2], texts[0]]) == 1
    assert evaluation.ndcg("missing", texts) == 0
    assert evaluation.ndcg("acme", []) == 0


@pytest.mark.parametrize("score", [0, 6, float("nan"), float("inf")])
def test_judge_rejects_scores_outside_declared_scale(score):
    with pytest.raises(ValidationError):
        evaluation.AnswerEval(feedback="Invalid score", accuracy=score, completeness=3, relevance=3)


def test_retrieval_only_report_does_not_call_answer_or_judge(monkeypatch, tmp_path):
    question = evaluation.TestQuestion(
        question="When?", keywords=[], reference_answer="2015", category="direct_fact"
    )
    calls = []

    class OfflineEngine:
        def retrieve(self, query, role):
            calls.append((query, role))
            return [SimpleNamespace(text="Founded in 2015")], query

    monkeypatch.setattr(evaluation, "RAGEngine", OfflineEngine)
    monkeypatch.setattr(evaluation, "load_tests", lambda: [question])
    monkeypatch.setattr(evaluation, "judge", lambda *_: pytest.fail("Retrieval-only must not call a judge"))
    output = tmp_path / "evaluation.json"
    monkeypatch.setattr("sys.argv", ["evaluation", "--retrieval-only", "--limit", "1", "--out", str(output)])
    evaluation.main()
    report = json.loads(output.read_text(encoding="utf-8"))
    assert calls == [("When?", "admin")]
    assert report["report"]["overall"] == {"mrr": 1.0, "ndcg": 1.0, "coverage": 1.0}
    assert "accuracy" not in report["rows"][0]


def test_judge_uses_validated_structured_response(monkeypatch):
    question = evaluation.TestQuestion(question="When?", keywords=["2015"], reference_answer="2015", category="fact")

    def structured(messages, response_model):
        assert "2015" in messages[0]["content"]
        assert "Founded in 2015" in messages[0]["content"]
        return response_model(feedback="Matches", accuracy=5, completeness=5, relevance=5)

    monkeypatch.setattr(evaluation, "structured", structured)
    assert evaluation.judge(question, "Founded in 2015").accuracy == 5
