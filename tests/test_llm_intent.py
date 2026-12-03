from unittest.mock import Mock

from final_workshop.agent.intent import Intent
from final_workshop.agent.llm_intent import IntentExtraction, LLMIntentRecognizer


def make_recognizer(raw_result):
    llm_client = Mock()
    llm_client.generate_structured.return_value = (
        IntentExtraction.model_validate(raw_result)
    )
    return LLMIntentRecognizer(llm_client)


def test_follow_up_recovers_explicit_note_when_model_omits_it():
    recognizer = make_recognizer(
        {
            "intent": "add_follow_up",
            "case_reference": "CASE-1001",
            "title": None,
            "report": None,
            "note": None,
        }
    )

    result = recognizer.recognize(
        "Add a follow-up note to case CASE-1001: "
        "Please check progress at 5:00 pm."
    )

    assert result.intent == Intent.ADD_FOLLOW_UP
    assert result.note == "Please check progress at 5:00 pm."
    assert result.validation_error is None


def test_follow_up_still_requests_note_without_explicit_delimiter():
    recognizer = make_recognizer(
        {
            "intent": "add_follow_up",
            "case_reference": "CASE-1001",
            "title": None,
            "report": None,
            "note": None,
        }
    )

    result = recognizer.recognize(
        "Add a follow-up note to case CASE-1001"
    )

    assert result.note is None
    assert result.validation_error == (
        "Please provide the internal note you want to add."
    )
