import json

import pytest

from final_workshop.agent.agent_quality.evaluation import (
    score_intent_extraction,
    summarize_citation_trials,
    summarize_intent_trials,
    summarize_result_file,
)


def _intent_trial(
    case_id,
    group,
    run,
    expected,
    actual,
    error=None,
):
    return {
        "case_id": case_id,
        "paraphrase_group": group,
        "run": run,
        "expected": expected,
        "actual": actual,
        "scores": score_intent_extraction(expected, actual),
        "error": error,
        "elapsed_ms": 100.0,
    }


def test_extraction_score_normalizes_whitespace_and_detects_extra_fields():
    expected = {
        "intent": "add_follow_up",
        "case_reference": "CASE-1",
        "title": None,
        "report": None,
        "note": "Check the leak: return Friday.",
    }
    actual = {
        "intent": "add_follow_up",
        "case_reference": " case-1 ",
        "title": None,
        "report": None,
        "note": "Check the leak:\nreturn Friday.",
    }

    score = score_intent_extraction(expected, actual)
    assert score["exact_extraction_correct"]

    actual["title"] = "Invented title"
    score = score_intent_extraction(expected, actual)
    assert not score["field_matches"]["title"]
    assert not score["exact_extraction_correct"]


def test_intent_summary_separates_accuracy_repeatability_and_paraphrases():
    expected_a = {
        "intent": "check_repair_status",
        "case_reference": "R-1",
        "title": None,
        "report": None,
        "note": None,
    }
    expected_b = {
        "intent": "check_repair_status",
        "case_reference": "R-2",
        "title": None,
        "report": None,
        "note": None,
    }
    correct_a = expected_a.copy()
    correct_b = expected_b.copy()
    wrong_b = {**expected_b, "intent": "unknown", "note": "Invented"}
    trials = [
        _intent_trial("a", "status", 1, expected_a, correct_a),
        _intent_trial("b", "status", 1, expected_b, correct_b),
        _intent_trial("a", "status", 2, expected_a, correct_a),
        _intent_trial("b", "status", 2, expected_b, wrong_b),
    ]

    summary = summarize_intent_trials(trials)
    assert summary["intent_accuracy"] == {
        "correct": 3,
        "total": 4,
        "percent": 75.0,
    }
    assert summary["intent_accuracy_on_successful_responses"]["percent"] == 75.0
    assert summary["field_accuracy_on_present_values"]["case_reference"] == {
        "correct": 4,
        "total": 4,
        "percent": 100.0,
    }
    assert summary["paraphrase_group_all_correct"]["percent"] == 50.0
    assert summary["repeatability_by_case"]["percent"] == 50.0
    assert summary["latency_ms"]["median"] == 100.0
    assert summary["null_field_hallucinations"]["note"] == {
        "count": 1,
        "total": 4,
        "percent": 25.0,
    }


def test_citation_summary_counts_reviewer_scores_and_rejects_invalid_values():
    trials = [
        {
            "error": None,
            "elapsed_ms": 100.0,
            "citation_metadata_matches_expected": True,
            "review": {
                "citation_support": "pass",
                "answer_completeness": "partial",
            },
        },
        {
            "error": None,
            "elapsed_ms": 120.0,
            "citation_metadata_matches_expected": False,
            "review": {
                "citation_support": None,
                "answer_completeness": None,
            },
        },
    ]

    summary = summarize_citation_trials(trials)
    assert summary["citation_metadata_matches_expected"]["percent"] == 50.0
    assert summary["review"]["citation_support"]["counts"]["pass"] == 1
    assert summary["review"]["citation_support"]["unreviewed"] == 1

    trials[1]["review"]["citation_support"] = "maybe"
    with pytest.raises(ValueError, match="use pass, partial, fail, or null"):
        summarize_citation_trials(trials)


def test_summarize_result_file_persists_updated_citation_scores(tmp_path):
    path = tmp_path / "evaluation.json"
    path.write_text(json.dumps({
        "metadata": {"model": "test-model"},
        "citation": {
            "summary": {},
            "trials": [{
                "error": None,
                "elapsed_ms": 100.0,
                "citation_metadata_matches_expected": True,
                "review": {
                    "citation_support": "pass",
                    "answer_completeness": "partial",
                },
            }],
        },
    }))

    summary = summarize_result_file(path)
    persisted = json.loads(path.read_text())
    assert (
        summary["citation"]["review"]["citation_support"]["counts"]["pass"]
        == 1
    )
    assert persisted["citation"]["summary"] == summary["citation"]
