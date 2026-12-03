
from enum import Enum
from dataclasses import dataclass


class Intent(str, Enum):
    CHECK_REPAIR_STATUS = "check_repair_status"
    REPORT_NEW_REPAIR = "report_new_repair"
    POLICY_QUESTION = "policy_question"
    ADD_FOLLOW_UP = "add_follow_up"
    GENERAL_CHAT = "general_chat"
    OUT_OF_SCOPE = "out_of_scope"
    CONFIRM = "confirm"
    CANCEL = "cancel"
    UNKNOWN = "unknown"



@dataclass
class IntentResult:
    intent: Intent
    original_message: str
    case_reference: str | None = None
    title: str | None = None
    report: str | None = None
    note: str | None = None
    validation_error: str | None = None


def recognize_intent(message: str) -> IntentResult:
    """
    Identify the user's intent using simple, deterministic rules.

    This is an initial implementation. We can improve the language
    understanding later without changing the safety workflow.
    """

    normalized = message.strip().lower()
    words = set(normalized.replace("?", "").replace(".", "").split())

    if not normalized:
        return IntentResult(Intent.UNKNOWN, message)

    # Confirmation and cancellation must be explicit standalone messages.
    if normalized in {"confirm", "yes, confirm", "confirm it", "yes"}:
        return IntentResult(Intent.CONFIRM, message)

    if normalized in {"cancel", "no, cancel", "cancel it", "no"}:
        return IntentResult(Intent.CANCEL, message)

    # The worker wants to leave an internal note on an existing case.
    follow_up_phrases = {
        "add a note",
        "add follow-up",
        "add a follow-up",
        "leave a note",
        "leave a follow-up",
        "add follow up",
    }

    if any(phrase in normalized for phrase in follow_up_phrases):
        return IntentResult(Intent.ADD_FOLLOW_UP, message)

    # Questions about the progress or completion of an existing repair.
    status_terms = {
        "check","status", "update", "progress", "completed",
        "complete", "finished", "fixed", "repaired",
    }

    if (
        words.intersection(status_terms)
        and words.intersection({"repair", "repairs", "case", "work", "tap", "door"})
    ):
        return IntentResult(Intent.CHECK_REPAIR_STATUS, message)

    # A new report or request for a repair.
    report_phrases = {
        "report a repair",
        "report repair",
        "new repair",
        "request a repair",
        "need a repair",
        "something is broken",
        "something is damaged",
    }

    if any(phrase in normalized for phrase in report_phrases):
        return IntentResult(Intent.REPORT_NEW_REPAIR, message)

    # Questions about responsibilities, rules or municipal policy.
    policy_terms = {
        "responsible", "responsibility", "policy",
        "rules", "guidance", "obligation", "allowed",
    }

    if words.intersection(policy_terms):
        return IntentResult(Intent.POLICY_QUESTION, message)

    return IntentResult(Intent.UNKNOWN, message)
