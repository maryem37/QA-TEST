"""Compare generated test cases with a human-reviewed reference revision."""

import argparse
import csv
import json
import os
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from math import sqrt
from pathlib import Path
from typing import TypedDict
from urllib.parse import urlparse

import requests
from nltk.tokenize import wordpunct_tokenize  # type: ignore[import-untyped]
from nltk.translate.bleu_score import (  # type: ignore[import-untyped]
    SmoothingFunction,
    corpus_bleu,
)
from nltk.translate.chrf_score import corpus_chrf  # type: ignore[import-untyped]
from rouge_score import rouge_scorer  # type: ignore[import-untyped]

from schemas.models import CaseList, TestCase

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CANDIDATE_REVISION = "61dc67c"
DEFAULT_REFERENCE_REVISION = "9e7d616"


class MetricScores(TypedDict):
    bleu1: float
    bleu4: float
    rouge1_f1: float
    rouge2_f1: float
    rougeL_f1: float
    chrf: float
    exact_match: float
    semantic_cosine: float | None
    semantic_model: str | None


class EvaluationResult(TypedDict):
    candidate_count: int
    reference_count: int
    paired_count: int
    unpaired_candidate_count: int
    unpaired_reference_count: int
    paired_candidate_pct: float
    scores: MetricScores


class HumanReviewMetrics(TypedDict):
    reviewed: int
    pending: int
    accepted_without_major_edits: int
    acceptance_rate: float | None


class QualitySignals(TypedDict):
    requirements_total: int
    requirements_with_cases: int
    requirement_coverage: float
    requirements_with_automation: int
    requirement_automation_coverage: float
    automated_cases: int
    case_automation_coverage: float
    executed_cases: int
    not_run_cases: int
    test_results: dict[str, int]
    human_review: HumanReviewMetrics
    mutations_total: int
    mutations_detected: int
    mutation_score: float


def load_cases(revision: str) -> dict[str, TestCase]:
    try:
        listing = subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", revision, "cases"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout
    except subprocess.CalledProcessError as error:
        raise RuntimeError(f"Cannot list cases at Git revision {revision}") from error

    files = [
        path
        for path in listing.splitlines()
        if path.startswith("cases/REQ-") and path.endswith(".json")
    ]
    if not files:
        raise ValueError(f"No generated case files found at Git revision {revision}")

    cases: dict[str, TestCase] = {}
    for path in files:
        try:
            raw = subprocess.run(
                ["git", "show", f"{revision}:{path}"],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
            ).stdout
        except subprocess.CalledProcessError as error:
            raise RuntimeError(f"Cannot read {path} at Git revision {revision}") from error

        case_list = CaseList.model_validate_json(raw)
        for case in case_list.cases:
            if case.id in cases:
                raise ValueError(f"Duplicate case ID at {revision}: {case.id}")
            cases[case.id] = case
    return cases


def case_text(case: TestCase) -> str:
    parts = [case.title, *case.preconditions]
    for step in case.steps:
        parts.extend((step.action, step.expected))
    return " ".join(part.strip() for part in parts if part.strip())


def mean_semantic_cosine(
    hypotheses: list[str],
    references: list[str],
    model: str,
    ollama_base_url: str,
) -> float:
    if not hypotheses or len(hypotheses) != len(references):
        raise ValueError("Hypotheses and references must be non-empty and have equal length")

    parsed_url = urlparse(ollama_base_url)
    if parsed_url.scheme != "http" or parsed_url.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise ValueError("Semantic evaluation only supports a local Ollama endpoint")

    with requests.Session() as session:
        session.trust_env = False
        response = session.post(
            f"{ollama_base_url.rstrip('/')}/api/embed",
            json={"model": model, "input": hypotheses + references},
            timeout=180,
        )
    response.raise_for_status()
    payload = response.json()
    embeddings = payload.get("embeddings") if isinstance(payload, dict) else None
    if not isinstance(embeddings, list) or len(embeddings) != 2 * len(hypotheses):
        raise ValueError("Ollama returned an unexpected number of embeddings")

    hypothesis_vectors = embeddings[: len(hypotheses)]
    reference_vectors = embeddings[len(hypotheses) :]
    similarities: list[float] = []
    for left, right in zip(hypothesis_vectors, reference_vectors):
        if (
            not isinstance(left, list)
            or not isinstance(right, list)
            or not left
            or len(left) != len(right)
            or any(not isinstance(value, (int, float)) for value in left + right)
        ):
            raise ValueError("Ollama returned invalid embedding vectors")
        dot = sum(a * b for a, b in zip(left, right))
        norm_left = sqrt(sum(value * value for value in left))
        norm_right = sqrt(sum(value * value for value in right))
        if norm_left == 0 or norm_right == 0:
            raise ValueError("Ollama returned a zero-length embedding vector")
        similarities.append(max(-1.0, min(1.0, dot / (norm_left * norm_right))))
    return sum(similarities) / len(similarities)


def similarity_scores(
    hypotheses: list[str],
    references: list[str],
    semantic_model: str | None = None,
    ollama_base_url: str = "http://localhost:11434",
) -> MetricScores:
    if not hypotheses or len(hypotheses) != len(references):
        raise ValueError("Hypotheses and references must be non-empty and have equal length")

    hypothesis_text = [text.casefold() for text in hypotheses]
    reference_text = [text.casefold() for text in references]
    hypothesis_tokens = [wordpunct_tokenize(text) for text in hypothesis_text]
    reference_tokens = [wordpunct_tokenize(text) for text in reference_text]
    rouge = rouge_scorer.RougeScorer(
        ["rouge1", "rouge2", "rougeL"],
        use_stemmer=False,
    )
    rouge_scores = [
        rouge.score(reference, hypothesis)
        for hypothesis, reference in zip(hypothesis_text, reference_text)
    ]

    return {
        "bleu1": corpus_bleu(
            [[reference] for reference in reference_tokens],
            hypothesis_tokens,
            weights=(1, 0, 0, 0),
            smoothing_function=SmoothingFunction().method1,
        )
        * 100,
        "bleu4": corpus_bleu(
            [[reference] for reference in reference_tokens],
            hypothesis_tokens,
            smoothing_function=SmoothingFunction().method1,
        )
        * 100,
        "rouge1_f1": sum(score["rouge1"].fmeasure for score in rouge_scores)
        / len(rouge_scores)
        * 100,
        "rouge2_f1": sum(score["rouge2"].fmeasure for score in rouge_scores)
        / len(rouge_scores)
        * 100,
        "rougeL_f1": sum(score["rougeL"].fmeasure for score in rouge_scores)
        / len(rouge_scores)
        * 100,
        "chrf": corpus_chrf(
            reference_tokens,
            hypothesis_tokens,
            max_len=6,
            beta=2,
        )
        * 100,
        "exact_match": sum(
            hypothesis == reference
            for hypothesis, reference in zip(hypothesis_tokens, reference_tokens)
        )
        / len(hypothesis_text)
        * 100,
        "semantic_cosine": (
            mean_semantic_cosine(
                hypotheses,
                references,
                semantic_model,
                ollama_base_url,
            )
            if semantic_model
            else None
        ),
        "semantic_model": semantic_model,
    }


def evaluate(
    candidates: dict[str, TestCase],
    references: dict[str, TestCase],
    semantic_model: str | None = None,
    ollama_base_url: str = "http://localhost:11434",
) -> EvaluationResult:
    paired_ids = sorted(candidates.keys() & references.keys())
    if not paired_ids:
        raise ValueError("No matching case IDs; cannot compare outputs with references")

    scores = similarity_scores(
        [case_text(candidates[case_id]) for case_id in paired_ids],
        [case_text(references[case_id]) for case_id in paired_ids],
        semantic_model=semantic_model,
        ollama_base_url=ollama_base_url,
    )
    return {
        "candidate_count": len(candidates),
        "reference_count": len(references),
        "paired_count": len(paired_ids),
        "unpaired_candidate_count": len(candidates) - len(paired_ids),
        "unpaired_reference_count": len(references) - len(paired_ids),
        "paired_candidate_pct": len(paired_ids) / len(candidates) * 100,
        "scores": scores,
    }


def test_stem(case: TestCase) -> str:
    return f"test_{case.id.lower().replace('-', '_')}"


def has_automated_test(case: TestCase) -> bool:
    layer_dir = "api" if case.layer == "API" else "ui_playwright"
    return (ROOT / "tests" / layer_dir / f"{test_stem(case)}.py").is_file()


def initialize_review_template(cases: dict[str, TestCase], path: Path) -> None:
    path = path if path.is_absolute() else ROOT / path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=["case_id", "requirement_id", "decision", "notes"])
        writer.writeheader()
        for case in sorted(cases.values(), key=lambda item: item.id):
            writer.writerow(
                {
                    "case_id": case.id,
                    "requirement_id": case.requirement_id,
                    "decision": "pending",
                    "notes": "",
                }
            )


def human_review_metrics(path: Path, candidate_ids: set[str]) -> HumanReviewMetrics:
    decisions = {"accepted", "minor_edit", "major_edit", "rejected", "pending"}
    recorded: dict[str, str] = {}
    if path.is_file():
        with path.open(encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            if not {"case_id", "decision"} <= set(reader.fieldnames or []):
                raise ValueError(f"{path} must have case_id and decision columns")
            for row in reader:
                case_id = (row.get("case_id") or "").strip()
                decision = (row.get("decision") or "pending").strip().lower() or "pending"
                if case_id not in candidate_ids:
                    raise ValueError(f"Unknown case ID in human review file: {case_id}")
                if case_id in recorded:
                    raise ValueError(f"Duplicate human review for case: {case_id}")
                if decision not in decisions:
                    raise ValueError(f"Invalid decision for {case_id}: {decision}")
                recorded[case_id] = decision

    reviewed = sum(
        decision != "pending" for decision in recorded.values()
    )
    pending = len(candidate_ids) - reviewed
    accepted_without_major_edits = sum(
        decision in {"accepted", "minor_edit"} for decision in recorded.values()
    )
    acceptance_rate = (
        accepted_without_major_edits / reviewed * 100 if reviewed else None
    )
    return {
        "reviewed": reviewed,
        "pending": pending,
        "accepted_without_major_edits": accepted_without_major_edits,
        "acceptance_rate": acceptance_rate,
    }


def test_execution_metrics(cases: list[TestCase]) -> tuple[int, int, dict[str, int]]:
    automated = {test_stem(case) for case in cases if has_automated_test(case)}
    outcomes = Counter(
        {"PASSED": 0, "KNOWN_DEFECT": 0, "FAILED": 0, "SKIPPED": 0}
    )
    executed: set[str] = set()
    junit = ROOT / "reports" / "junit.xml"
    if junit.is_file():
        for testcase in ET.parse(junit).getroot().iter("testcase"):
            stem = (testcase.get("classname") or "").split(".")[-1]
            if stem not in automated:
                continue
            executed.add(stem)
            if testcase.find("failure") is not None or testcase.find("error") is not None:
                outcomes["FAILED"] += 1
            elif (skipped := testcase.find("skipped")) is not None:
                if "xfail" in (skipped.get("type") or ""):
                    outcomes["KNOWN_DEFECT"] += 1
                else:
                    outcomes["SKIPPED"] += 1
            else:
                outcomes["PASSED"] += 1
    return len(executed), len(automated - executed), dict(outcomes)


def mutation_metrics() -> tuple[int, int, float]:
    path = ROOT / "spec" / "mutation_results.json"
    results = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(results, list) or not results:
        raise ValueError(f"{path} must contain a non-empty list")
    if any(not isinstance(item, dict) or not isinstance(item.get("detected"), bool) for item in results):
        raise ValueError(f"Each mutation result in {path} must have a boolean detected field")
    total = len(results)
    detected = sum(item["detected"] for item in results)
    return total, detected, detected / total * 100


def quality_signals(
    candidates: dict[str, TestCase],
    references: dict[str, TestCase],
    human_review_path: Path,
) -> QualitySignals:
    requirement_ids = {
        path.stem for path in (ROOT / "requirements").glob("REQ-*.md")
    }
    candidate_requirements = {
        case.requirement_id for case in candidates.values()
    } & requirement_ids
    automated_cases = [
        case for case in references.values() if has_automated_test(case)
    ]
    automated_requirements = {
        case.requirement_id for case in automated_cases
    } & requirement_ids
    executed, not_run, test_results = test_execution_metrics(list(references.values()))
    mutation_total, mutations_detected, mutation_score = mutation_metrics()

    human_review_path = (
        human_review_path
        if human_review_path.is_absolute()
        else ROOT / human_review_path
    )
    return {
        "requirements_total": len(requirement_ids),
        "requirements_with_cases": len(candidate_requirements),
        "requirement_coverage": (
            len(candidate_requirements) / len(requirement_ids) * 100
            if requirement_ids
            else 0
        ),
        "requirements_with_automation": len(automated_requirements),
        "requirement_automation_coverage": (
            len(automated_requirements) / len(requirement_ids) * 100
            if requirement_ids
            else 0
        ),
        "automated_cases": len(automated_cases),
        "case_automation_coverage": (
            len(automated_cases) / len(references) * 100 if references else 0
        ),
        "executed_cases": executed,
        "not_run_cases": not_run,
        "test_results": test_results,
        "human_review": human_review_metrics(human_review_path, set(candidates)),
        "mutations_total": mutation_total,
        "mutations_detected": mutations_detected,
        "mutation_score": mutation_score,
    }


def format_report(
    result: EvaluationResult,
    signals: QualitySignals,
    candidate_revision: str,
    reference_revision: str,
) -> str:
    scores = result["scores"]
    human_review = signals["human_review"]
    test_results = signals["test_results"]
    acceptance = (
        f"{human_review['acceptance_rate']:.1f}% "
        f"({human_review['accepted_without_major_edits']}/{human_review['reviewed']} reviewed)"
        if human_review["acceptance_rate"] is not None
        else f"not measured ({human_review['pending']}/{result['candidate_count']} pending)"
    )
    semantic_score = scores["semantic_cosine"]
    semantic_model = scores["semantic_model"]
    semantic_row = (
        f"{semantic_score:.4f} cosine ({semantic_model})"
        if semantic_score is not None and semantic_model is not None
        else "not calculated (run with --semantic)"
    )
    semantic_signal = (
        f"Calculated with {semantic_model}: mean cosine similarity {semantic_score:.4f}."
        if semantic_score is not None and semantic_model is not None
        else "Not calculated; run with --semantic to use the local Ollama model."
    )
    remarks = [
        (
            f"- **BLEU-1 ({scores['bleu1']:.2f})** measures unigram precision with a brevity "
            "penalty; it shows word-level overlap, not the percentage of correct words."
        ),
        (
            f"- **BLEU-4 ({scores['bleu4']:.2f})** is lower than BLEU-1, indicating that "
            "four-word phrase overlap is weaker than individual-word overlap."
        ),
        (
            f"- **ROUGE-1 F1 ({scores['rouge1_f1']:.2f})** shows partial unigram precision/"
            "recall overlap between generated and reviewed descriptions."
        ),
        (
            f"- **ROUGE-2 F1 ({scores['rouge2_f1']:.2f})** is lower than ROUGE-1, indicating "
            "that fewer adjacent two-word phrases are shared."
        ),
        (
            f"- **ROUGE-L F1 ({scores['rougeL_f1']:.2f})** reflects shared word order; the "
            "lower score than ROUGE-1 suggests the descriptions are often rephrased."
        ),
        (
            f"- **chrF ({scores['chrf']:.2f})** shows partial character n-gram overlap, which "
            "can capture spelling and word-form similarity but not meaning."
        ),
        (
            f"- **Semantic cosine ({semantic_score:.4f}, {semantic_model})** reflects "
            "embedding similarity; it is model-dependent and is not a correctness probability."
            if semantic_score is not None and semantic_model is not None
            else "- **Semantic similarity** was not calculated; run with `--semantic` to use "
            "the configured local Ollama model."
        ),
        (
            f"- **Token-normalized exact match ({scores['exact_match']:.2f}%)**: no paired "
            "case has identical normalized text."
        ),
        (
            f"- **Schema validity ({result['candidate_count']}/{result['candidate_count']})** "
            "means every candidate parsed and matched the case schema; it does not prove its "
            "test assertions are correct."
        ),
        (
            f"- **Pairing ({result['paired_count']}/{result['candidate_count']})**: "
            f"{result['unpaired_candidate_count']} candidate cases were excluded because their "
            "IDs had no reviewed counterpart."
        ),
        (
            "Overall, these scores show surface wording similarity to the reviewed cases. "
            "Because the references were human-edited LLM outputs, they cannot establish "
            "standalone model quality or correctness."
        ),
    ]
    return "\n".join(
        [
            "# Historical LLM case-generation evaluation",
            "",
            f"- Candidate: `{candidate_revision}` (initial generated cases)",
            f"- Reference: `{reference_revision}` (human-reviewed cases)",
            "- Pairing: case ID; compared title, preconditions, actions, and expected results.",
            (
                "- BLEU is corpus-level, using NLTK word/punctuation tokenization with method-1 "
                "smoothing; ROUGE is macro-averaged F1 without stemming; chrF is macro-averaged "
                "with beta=2."
            ),
            "",
            "## Results",
            "",
            "| Metric | Score |",
            "|---|---:|",
            f"| BLEU-1 | {scores['bleu1']:.2f} |",
            f"| BLEU-4 | {scores['bleu4']:.2f} |",
            f"| ROUGE-1 F1 | {scores['rouge1_f1']:.2f} |",
            f"| ROUGE-2 F1 | {scores['rouge2_f1']:.2f} |",
            f"| ROUGE-L F1 | {scores['rougeL_f1']:.2f} |",
            f"| chrF | {scores['chrf']:.2f} |",
            f"| Semantic cosine | {semantic_row} |",
            f"| Token-normalized exact match | {scores['exact_match']:.2f}% |",
            "",
            "## Remarks",
            "",
            *remarks,
            "",
            "## Benchmark coverage",
            "",
            f"- Candidate cases schema-valid: {result['candidate_count']}/{result['candidate_count']}",
            f"- Reference cases: {result['reference_count']}",
            (
                f"- Paired by ID: {result['paired_count']} "
                f"({result['paired_candidate_pct']:.1f}% of candidates)"
            ),
            (
                f"- Unpaired candidates excluded from text metrics: "
                f"{result['unpaired_candidate_count']}"
            ),
            (
                f"- Reference-only cases excluded from text metrics: "
                f"{result['unpaired_reference_count']}"
            ),
            "",
            "## Additional evaluation signals",
            "",
            (
                f"- Requirements with generated cases: {signals['requirements_with_cases']}/"
                f"{signals['requirements_total']} ({signals['requirement_coverage']:.1f}%)."
            ),
            (
                f"- Requirements with at least one automated test: "
                f"{signals['requirements_with_automation']}/{signals['requirements_total']} "
                f"({signals['requirement_automation_coverage']:.1f}%)."
            ),
            (
                f"- Reviewed cases with automated tests: {signals['automated_cases']}/"
                f"{result['reference_count']} "
                f"({signals['case_automation_coverage']:.1f}%)."
            ),
            (
                f"- Generated test execution evidence: {signals['executed_cases']} executed, "
                f"{signals['not_run_cases']} not run; {test_results['PASSED']} passed, "
                f"{test_results['KNOWN_DEFECT']} expected known-defect xfails, "
                f"{test_results['FAILED']} unexpected failures, "
                f"{test_results['SKIPPED']} skipped."
            ),
            (
                f"- Human acceptance without major edits: {acceptance}. "
                "Record decisions in `spec/human_acceptance.csv` using accepted, minor_edit, "
                "major_edit, or rejected."
            ),
            (
                f"- Mutation score: {signals['mutations_detected']}/{signals['mutations_total']} "
                f"detected ({signals['mutation_score']:.1f}%)."
            ),
            f"- Semantic similarity: {semantic_signal}",
            "",
            (
                "These are text-similarity scores against one human-reviewed historical "
                "reference, not a correctness score. Valid paraphrases can score lower; "
                "matching wording can score higher without proving that a test is correct. "
                "The original cases were also generated by an LLM and subsequently edited by "
                "a human, so this is a single-run retrospective benchmark, not an independent "
                "blind test."
            ),
            "",
        ]
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-revision", default=DEFAULT_CANDIDATE_REVISION)
    parser.add_argument("--reference-revision", default=DEFAULT_REFERENCE_REVISION)
    parser.add_argument(
        "--human-review",
        type=Path,
        default=Path("spec/human_acceptance.csv"),
    )
    parser.add_argument("--init-review-template", action="store_true")
    parser.add_argument(
        "--semantic",
        action="store_true",
        help="Calculate local semantic similarity using Ollama embeddings",
    )
    parser.add_argument(
        "--semantic-model",
        default=os.getenv("SEMANTIC_MODEL", "bge-m3"),
    )
    parser.add_argument(
        "--ollama-base-url",
        default=os.getenv("OLLAMA_BASE_URL", "http://localhost:11434"),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("reports/llm_evaluation.md"),
    )
    args = parser.parse_args()

    candidates = load_cases(args.candidate_revision)
    references = load_cases(args.reference_revision)
    if args.init_review_template:
        initialize_review_template(candidates, args.human_review)
        print(f"Human review template written: {args.human_review}")
    report = format_report(
        evaluate(
            candidates,
            references,
            semantic_model=args.semantic_model if args.semantic else None,
            ollama_base_url=args.ollama_base_url,
        ),
        quality_signals(candidates, references, args.human_review),
        args.candidate_revision,
        args.reference_revision,
    )

    output = args.output if args.output.is_absolute() else ROOT / args.output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(report, encoding="utf-8", newline="\n")
    print(report, end="")
    print(f"Report written: {output}")


if __name__ == "__main__":
    main()
