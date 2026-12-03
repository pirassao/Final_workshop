"""Opt-in live-model evaluation for intent extraction and grounded answers."""

import argparse
import hashlib
import json
import math
import statistics
import sys
import time
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, Field

from final_workshop import config
from final_workshop.agent.conversation import ConversationManager, ConversationMessage
from final_workshop.agent.llm_intent import (
    ClassifiableIntent,
    LLMIntentRecognizer,
)
from final_workshop.agent.orchestrator import Orchestrator, POLICY_SYSTEM_PROMPT
from final_workshop.prompts.intent import INTENT_SYSTEM_PROMPT
from final_workshop.retrieval.policy import RetrievedChunk
from final_workshop.services.llm_client import LLMClient


FIELD_NAMES = ("case_reference", "title", "report", "note")
REVIEW_SCORES = {"pass", "partial", "fail"}
EVALUATOR_VERSION = "1.1.0"
SUITE_PATH = Path(__file__).with_name("golden_set.json")


class ExpectedIntent(BaseModel):
    intent: ClassifiableIntent
    case_reference: str | None
    title: str | None
    report: str | None
    note: str | None


class IntentCase(BaseModel):
    case_id: str
    paraphrase_group: str
    message: str
    expected: ExpectedIntent
    conversation_history: list[ConversationMessage] = Field(default_factory=list)


class ExpectedCitation(BaseModel):
    document_id: str
    page: int = Field(ge=1)
    document_name: str | None = None


class CitationPassage(BaseModel):
    document_id: str
    page: int = Field(ge=1)
    text: str
    document_name: str | None = None
    usage_status: str = "usable_with_checks"
    warnings: list[str] = Field(default_factory=list)
    reason_codes: list[str] = Field(default_factory=list)

    def to_chunk(self) -> RetrievedChunk:
        return RetrievedChunk(
            document_id=self.document_id,
            page=self.page,
            text=self.text,
            pages=(self.page,),
            warnings=tuple(self.warnings),
            usage_status=self.usage_status,
            reason_codes=tuple(self.reason_codes),
            document_name=self.document_name,
        )


class CitationCase(BaseModel):
    case_id: str
    question: str
    passages: list[CitationPassage]
    expected_citations: list[ExpectedCitation]
    required_facts: list[str]
    must_abstain: bool


class EvaluationSet(BaseModel):
    suite_version: str
    notice: str
    intent_cases: list[IntentCase]
    citation_cases: list[CitationCase]


class StaticRetriever:
    def __init__(self, chunks: list[RetrievedChunk]):
        self.chunks = chunks

    def search(self, query: str, top_k: int = 5) -> list[RetrievedChunk]:
        return self.chunks[:top_k]


class EvaluationIntentRecognizer:
    def __init__(self, llm_client: LLMClient):
        self.llm_client = llm_client


def _normalize(value: str | None) -> str | None:
    if value is None:
        return None
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def score_intent_extraction(
    expected: dict[str, str | None],
    actual: dict[str, str | None] | None,
) -> dict:
    """Compare intent and explicitly expected fields without fuzzy matching."""
    if actual is None:
        return {
            "intent_correct": False,
            "field_matches": {name: False for name in FIELD_NAMES},
            "exact_extraction_correct": False,
        }

    field_matches = {
        name: _normalize(actual.get(name)) == _normalize(expected.get(name))
        for name in FIELD_NAMES
    }
    return {
        "intent_correct": actual.get("intent") == expected.get("intent"),
        "field_matches": field_matches,
        "exact_extraction_correct": (
            actual.get("intent") == expected.get("intent")
            and all(field_matches.values())
        ),
    }


def summarize_intent_trials(trials: list[dict]) -> dict:
    attempted = len(trials)
    successful = [trial for trial in trials if trial["error"] is None]
    by_intent: dict[str, list[dict]] = defaultdict(list)
    by_case_run: dict[tuple[str, int], list[dict]] = defaultdict(list)
    by_case: dict[str, list[dict]] = defaultdict(list)
    present_fields: dict[str, list[bool]] = {
        name: [] for name in FIELD_NAMES
    }
    null_fields: dict[str, list[bool]] = {
        name: [] for name in FIELD_NAMES
    }

    for trial in trials:
        expected = trial["expected"]
        scores = trial["scores"]
        by_intent[expected["intent"]].append(trial)
        by_case_run[(trial["paraphrase_group"], trial["run"])].append(trial)
        by_case[trial["case_id"]].append(trial)
        for name in FIELD_NAMES:
            if expected[name] is not None:
                present_fields[name].append(scores["field_matches"][name])
            elif trial["error"] is None:
                null_fields[name].append(
                    trial["actual"][name] is not None
                )

    group_trials = [
        items for items in by_case_run.values()
        if len({item["case_id"] for item in items}) > 1
    ]
    repeated_cases = [
        items for items in by_case.values()
        if len(items) > 1 and all(item["error"] is None for item in items)
    ]

    def accuracy(items: list[dict], key: str) -> dict:
        correct = sum(bool(item["scores"][key]) for item in items)
        return {
            "correct": correct,
            "total": len(items),
            "percent": _percent(correct, len(items)),
        }

    paraphrase_groups_passed = sum(
        all(item["scores"]["intent_correct"] for item in items)
        for items in group_trials
    )
    repeatable_cases = sum(
        len({item["actual"]["intent"] for item in items}) == 1
        for items in repeated_cases
    )

    return {
        "attempted": attempted,
        "successful_responses": len(successful),
        "errors": attempted - len(successful),
        "intent_accuracy": accuracy(trials, "intent_correct"),
        "intent_accuracy_on_successful_responses": accuracy(
            successful, "intent_correct"
        ),
        "exact_extraction_accuracy": accuracy(
            trials, "exact_extraction_correct"
        ),
        "exact_extraction_accuracy_on_successful_responses": accuracy(
            successful, "exact_extraction_correct"
        ),
        "field_accuracy_on_present_values": {
            name: {
                "correct": sum(values),
                "total": len(values),
                "percent": _percent(sum(values), len(values)),
            }
            for name, values in present_fields.items()
        },
        "null_field_hallucinations": {
            name: {
                "count": sum(values),
                "total": len(values),
                "percent": _percent(sum(values), len(values)),
            }
            for name, values in null_fields.items()
        },
        "accuracy_by_expected_intent": {
            intent: accuracy(items, "intent_correct")
            for intent, items in sorted(by_intent.items())
        },
        "paraphrase_group_all_correct": {
            "groups_and_runs_passed": paraphrase_groups_passed,
            "groups_and_runs_total": len(group_trials),
            "percent": _percent(paraphrase_groups_passed, len(group_trials)),
        },
        "repeatability_by_case": {
            "cases_with_at_least_two_successful_runs": len(repeated_cases),
            "cases_excluded_due_to_errors": len(by_case) - len(repeated_cases),
            "cases_with_identical_intents": repeatable_cases,
            "percent": _percent(repeatable_cases, len(repeated_cases)),
        },
        "latency_ms": _latency_summary(trials),
    }


def _percent(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(100 * numerator / denominator, 1)


def _latency_summary(trials: list[dict]) -> dict:
    values = sorted(float(trial["elapsed_ms"]) for trial in trials)
    if not values:
        return {
            "calls": 0,
            "mean": None,
            "median": None,
            "p95": None,
        }
    return {
        "calls": len(values),
        "mean": round(statistics.mean(values), 1),
        "median": round(statistics.median(values), 1),
        "p95": round(values[math.ceil(0.95 * len(values)) - 1], 1),
    }


def _citation_key(document_id: str, page: int) -> tuple[str, int]:
    return document_id.strip().casefold(), page


def summarize_citation_trials(trials: list[dict]) -> dict:
    total = len(trials)
    metadata_matches = sum(
        trial["citation_metadata_matches_expected"]
        for trial in trials
        if trial["error"] is None
    )
    successful = sum(trial["error"] is None for trial in trials)

    def reviews_for(field: str) -> dict:
        counts = {score: 0 for score in sorted(REVIEW_SCORES)}
        invalid: list[str] = []
        for trial in trials:
            score = trial["review"].get(field)
            if score is None:
                continue
            if score not in REVIEW_SCORES:
                invalid.append(str(score))
            else:
                counts[score] += 1
        if invalid:
            raise ValueError(
                f"Invalid {field} review scores {invalid}; use pass, partial, "
                "fail, or null."
            )
        reviewed = sum(counts.values())
        return {
            "counts": counts,
            "reviewed": reviewed,
            "unreviewed": total - reviewed,
            "percent_of_reviewed": {
                score: _percent(count, reviewed)
                for score, count in counts.items()
            },
        }

    return {
        "attempted": total,
        "successful_responses": successful,
        "errors": total - successful,
        "citation_metadata_matches_expected": {
            "count": metadata_matches,
            "successful_responses": successful,
            "percent": _percent(metadata_matches, successful),
        },
        "review": {
            "citation_support": reviews_for("citation_support"),
            "answer_completeness": reviews_for("answer_completeness"),
        },
        "latency_ms": _latency_summary(trials),
    }


def _prompt_fingerprint(prompt: str) -> str:
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def _expected_intent(case: IntentCase) -> dict:
    data = case.expected.model_dump()
    data["intent"] = case.expected.intent.value
    return data


def _run_intent_trials(
    cases: list[IntentCase],
    runs: int,
    llm_client: LLMClient,
) -> list[dict]:
    recognizer = LLMIntentRecognizer(llm_client)
    trials = []
    for case in cases:
        expected = _expected_intent(case)
        for run in range(1, runs + 1):
            started = time.perf_counter()
            actual = None
            error = None
            try:
                result = recognizer.recognize(
                    case.message,
                    conversation_history=case.conversation_history,
                )
                actual = {
                    "intent": result.intent.value,
                    **{name: getattr(result, name) for name in FIELD_NAMES},
                }
            except RuntimeError as exc:
                error = f"{type(exc).__name__}: {str(exc)[:500]}"
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            trials.append({
                "case_id": case.case_id,
                "paraphrase_group": case.paraphrase_group,
                "run": run,
                "input": case.message,
                "expected": expected,
                "actual": actual,
                "scores": score_intent_extraction(expected, actual),
                "elapsed_ms": elapsed_ms,
                "request_count": 1,
                "error": error,
            })
    return trials


def _run_citation_trials(
    cases: list[CitationCase],
    runs: int,
    llm_client: LLMClient,
) -> list[dict]:
    trials = []
    for case in cases:
        chunks = [passage.to_chunk() for passage in case.passages]
        for run in range(1, runs + 1):
            recognizer = EvaluationIntentRecognizer(llm_client)
            orchestrator = Orchestrator(
                case_client=None,
                conversation_manager=ConversationManager(),
                intent_recognizer=recognizer,
                policy_retriever=StaticRetriever(chunks),
            )
            started = time.perf_counter()
            answer = None
            error = None
            try:
                answer = orchestrator._answer_policy(case.question)
            except RuntimeError as exc:
                error = f"{type(exc).__name__}: {str(exc)[:500]}"
            elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
            citations = [
                {
                    "document_id": citation["document_id"],
                    "page": citation["page"],
                    **(
                        {"document_name": citation["document_name"]}
                        if citation.get("document_name")
                        else {}
                    ),
                }
                for citation in orchestrator.citations
            ]
            expected_citations = [
                citation.model_dump(exclude_none=True)
                for citation in case.expected_citations
            ]
            expected_keys = sorted(
                _citation_key(item["document_id"], item["page"])
                for item in expected_citations
            )
            actual_keys = sorted(
                _citation_key(item["document_id"], item["page"])
                for item in citations
            )
            expected_names_match = all(
                not expected.get("document_name")
                or any(
                    _citation_key(actual["document_id"], actual["page"])
                    == _citation_key(
                        expected["document_id"], expected["page"]
                    )
                    and actual.get("document_name", "").strip().casefold()
                    == expected["document_name"].strip().casefold()
                    for actual in citations
                )
                for expected in expected_citations
            )
            trials.append({
                "case_id": case.case_id,
                "run": run,
                "question": case.question,
                "evidence": [passage.model_dump() for passage in case.passages],
                "required_facts_for_reviewer": case.required_facts,
                "must_abstain": case.must_abstain,
                "expected_citations": expected_citations,
                "citation_metadata": citations,
                "citation_metadata_matches_expected": (
                    actual_keys == expected_keys and expected_names_match
                ),
                "answer": answer,
                "elapsed_ms": elapsed_ms,
                "request_count": 1,
                "error": error,
                "review": {
                    "citation_support": None,
                    "answer_completeness": None,
                    "reviewer": "",
                    "notes": "",
                },
            })
    return trials


def _default_output_path() -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    return config.PROJECT_ROOT / "output" / f"llm-evaluation-{timestamp}.json"


def run_evaluation(
    suite: Literal["intent", "citation", "all"],
    runs: int,
    output_path: Path | None = None,
) -> Path:
    if runs < 1:
        raise ValueError("runs must be at least 1")
    evaluation_set = EvaluationSet.model_validate_json(SUITE_PATH.read_text())
    llm_client = LLMClient()
    result = {
        "metadata": {
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "evaluator_version": EVALUATOR_VERSION,
            "suite_version": evaluation_set.suite_version,
            "model": config.LLM_MODEL,
            "llm_host": urlsplit(config.LLM_BASE_URL).hostname,
            "runs_per_case": runs,
            "prompt_sha256": {
                "intent": _prompt_fingerprint(INTENT_SYSTEM_PROMPT),
                "policy_answer": _prompt_fingerprint(POLICY_SYSTEM_PROMPT),
            },
            "notice": evaluation_set.notice,
            "no_case_service_calls": True,
            "live_model_requests_only": True,
        },
    }
    try:
        if suite in {"intent", "all"}:
            trials = _run_intent_trials(
                evaluation_set.intent_cases, runs, llm_client
            )
            result["intent"] = {
                "summary": summarize_intent_trials(trials),
                "trials": trials,
            }
        if suite in {"citation", "all"}:
            trials = _run_citation_trials(
                evaluation_set.citation_cases, runs, llm_client
            )
            result["citation"] = {
                "summary": summarize_citation_trials(trials),
                "trials": trials,
            }
    finally:
        llm_client.close()

    destination = output_path or _default_output_path()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)
        file.write("\n")
    return destination


def summarize_result_file(path: Path) -> dict:
    result = json.loads(path.read_text(encoding="utf-8"))
    summaries = {}
    if "intent" in result:
        summaries["intent"] = summarize_intent_trials(
            result["intent"]["trials"]
        )
        result["intent"]["summary"] = summaries["intent"]
    if "citation" in result:
        summaries["citation"] = summarize_citation_trials(
            result["citation"]["trials"]
        )
        result["citation"]["summary"] = summaries["citation"]
    temporary_path = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        with temporary_path.open("x", encoding="utf-8") as temporary_file:
            json.dump(result, temporary_file, ensure_ascii=False, indent=2)
            temporary_file.write("\n")
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)
    return {"metadata": result["metadata"], **summaries}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run or summarize the opt-in live LLM evaluation suite."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser("run", help="Run live model evaluations.")
    run_parser.add_argument(
        "--suite",
        choices=("intent", "citation", "all"),
        default="all",
    )
    run_parser.add_argument(
        "--runs",
        type=int,
        default=2,
        help="Independent model calls per case (default: 2).",
    )
    run_parser.add_argument(
        "--output",
        type=Path,
        help="Write results here; defaults to a timestamped file under output/.",
    )
    summary_parser = commands.add_parser(
        "summarize",
        help="Recalculate and save metrics after reviewer annotations.",
    )
    summary_parser.add_argument("result_file", type=Path)
    args = parser.parse_args()

    try:
        if args.command == "run":
            result_path = run_evaluation(
                args.suite,
                args.runs,
                args.output,
            )
            print(f"Saved evaluation results to {result_path}")
        else:
            print(json.dumps(
                summarize_result_file(args.result_file),
                ensure_ascii=False,
                indent=2,
            ))
    except (RuntimeError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"Evaluation failed: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
