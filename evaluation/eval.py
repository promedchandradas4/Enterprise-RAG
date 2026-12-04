"""Evaluate retrieval and answer quality on the 150 test questions (from week 5).

    python -m evaluation.eval --retrieval-only        # cheap: MRR, nDCG, keyword coverage
    python -m evaluation.eval --limit 30              # + LLM-as-a-judge answer scores
    python -m evaluation.eval --out results.json

Runs as role=admin so every document is searchable.
"""

import argparse
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, Field

from rag.answer import RAGEngine
from rag.llm import structured
from rag.logging_conf import setup_logging

TESTS = Path(__file__).parent / "tests.jsonl"


class TestQuestion(BaseModel):
    question: str
    keywords: list[str]
    reference_answer: str
    category: str


class AnswerEval(BaseModel):
    feedback: str = Field(description="Concise feedback comparing the answer with the reference")
    accuracy: float = Field(ge=1, le=5, description="1 (wrong) to 5 (perfectly accurate)")
    completeness: float = Field(ge=1, le=5, description="1 (missing key info) to 5 (all reference info present)")
    relevance: float = Field(ge=1, le=5, description="1 (off-topic) to 5 (directly answers, nothing extra)")


def load_tests() -> list[TestQuestion]:
    with open(TESTS, encoding="utf-8") as f:
        return [TestQuestion(**json.loads(line)) for line in f if line.strip()]


def reciprocal_rank(keyword: str, texts: list[str]) -> float:
    for rank, text in enumerate(texts, start=1):
        if keyword.lower() in text.lower():
            return 1.0 / rank
    return 0.0


def ndcg(keyword: str, texts: list[str]) -> float:
    rel = [1 if keyword.lower() in t.lower() else 0 for t in texts]
    dcg = sum(r / math.log2(i + 2) for i, r in enumerate(rel))
    ideal = sum(r / math.log2(i + 2) for i, r in enumerate(sorted(rel, reverse=True)))
    return dcg / ideal if ideal else 0.0


def judge(test: TestQuestion, answer: str) -> AnswerEval:
    prompt = f"""You are an expert evaluator of answers from a company knowledge assistant.
Question: {test.question}
Reference answer: {test.reference_answer}
Generated answer: {answer}

Score accuracy, completeness and relevance from 1 to 5. Any factually wrong answer must get accuracy 1."""
    return structured([{"role": "user", "content": prompt}], AnswerEval)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--retrieval-only", action="store_true")
    parser.add_argument("--out", type=str, default=None)
    args = parser.parse_args()
    setup_logging()

    engine = RAGEngine()
    tests = load_tests()[: args.limit]
    rows, by_cat = [], defaultdict(list)

    for n, test in enumerate(tests, start=1):
        if args.retrieval_only:
            chunks, _ = engine.retrieve(test.question, role="admin")
            answer = None
        else:
            result = engine.answer(test.question, role="admin")
            chunks, answer = result.chunks, result.answer
        texts = [c.text for c in chunks]
        keywords = test.keywords or [test.reference_answer]  # a row without keywords must not crash the run
        row = {
            "question": test.question,
            "category": test.category,
            "mrr": statistics.mean(reciprocal_rank(k, texts) for k in keywords),
            "ndcg": statistics.mean(ndcg(k, texts) for k in keywords),
            "coverage": sum(any(k.lower() in t.lower() for t in texts) for k in keywords) / len(keywords),
        }
        if answer is not None:
            verdict = judge(test, answer)
            row.update(answer=answer, **verdict.model_dump())
        rows.append(row)
        by_cat[test.category].append(row)
        print(f"[{n}/{len(tests)}] mrr={row['mrr']:.2f} cov={row['coverage']:.2f} {test.question[:70]}")

    def summary(items):
        keys = ["mrr", "ndcg", "coverage"] + ([] if args.retrieval_only else ["accuracy", "completeness", "relevance"])
        return {k: round(statistics.mean(r[k] for r in items), 3) for k in keys} if items else {}

    report = {"overall": summary(rows), "by_category": {c: summary(v) for c, v in sorted(by_cat.items())}}
    print(json.dumps(report, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps({"report": report, "rows": rows}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
