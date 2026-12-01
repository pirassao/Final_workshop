
from .intent import Intent, IntentResult
from ..services.llm_client import LLMClient


INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "intent": {
            "type": "string",
            "enum": [
                "check_repair_status",
                "report_new_repair",
                "add_follow_up",
                "policy_question",
                "unknown",
            ],
        },
        "case_reference": {"type": ["string", "null"]},
        "title": {"type": ["string", "null"]},
        "report": {"type": ["string", "null"]},
        "note": {"type": ["string", "null"]},
    },
    "required": [
        "intent",
        "case_reference",
        "title",
        "report",
        "note",
    ],
    "additionalProperties": False,
}



SYSTEM_PROMPT = """
You classify messages from housing repairs staff.

Classify the staff member's request as one of:
- check_repair_status
- report_new_repair
- add_follow_up
- policy_question
- unknown

Extract only information explicitly provided in the message.
Never invent case references, titles, reports or notes.
Use null for fields that are not present.

IMPORTANT TITLE RULE:
Only populate the title field when the staff member explicitly
provides a title or clearly labels a phrase as the title.
Do not create a title from the repair description.
Do not copy the report into the title field.
If no explicit title is provided, use null.

A request to check whether a repair is finished or completed is
check_repair_status, even if the message is phrased as a question.

A request to record a new repair is report_new_repair.
A request to add an internal note to an existing case is add_follow_up.
A follow-up note is an internal note, not a message to a resident.

Do not treat a request to record something as confirmation to save it.
"""



class LLMIntentRecognizer:
    def __init__(self, llm_client: LLMClient):
        self.llm_client = llm_client

    
    def recognize(self, message: str) -> IntentResult:
        normalized = message.strip().lower()

        # Confirmation commands are deterministic, not model decisions.
        if normalized in {"confirm", "yes, confirm", "confirm it"}:
            return IntentResult(Intent.CONFIRM, message)

        if normalized in {"cancel", "no, cancel", "cancel it"}:
            return IntentResult(Intent.CANCEL, message)

        result = self.llm_client.generate_json(
            prompt=message,
            schema_name="repair_intent",
            schema=INTENT_SCHEMA,
            system_prompt=SYSTEM_PROMPT,
        )

        intent = Intent(result["intent"])
        case_reference = result["case_reference"]
        title = result["title"]
        report = result["report"]
        note = result["note"]

        # Normalize extracted strings.
        case_reference = case_reference.strip() if case_reference else None
        title = title.strip() if title else None
        report = report.strip() if report else None
        note = note.strip() if note else None

        validation_error = None

        if intent == Intent.CHECK_REPAIR_STATUS:
            if not case_reference:
                validation_error = (
                    "Please provide the case reference so I can check the repair."
                )

        elif intent == Intent.REPORT_NEW_REPAIR:
            if not report:
                validation_error = (
                    "Please describe the repair problem you want to report."
                )
            elif not title:
                validation_error = (
                    "I have the repair description. Please also provide a short title."
                )
            elif len(title) > 120:
                validation_error = (
                    "The repair title must be no more than 120 characters."
                )
            elif len(report) > 2000:
                validation_error = (
                    "The repair description must be no more than 2000 characters."
                )

        elif intent == Intent.ADD_FOLLOW_UP:
            if not case_reference:
                validation_error = (
                    "Please provide the case reference for the follow-up note."
                )
            elif not note:
                validation_error = (
                    "Please provide the internal note you want to add."
                )
            elif len(note) > 1000:
                validation_error = (
                    "The follow-up note must be no more than 1000 characters."
                )

        return IntentResult(
            intent=intent,
            original_message=message,
            case_reference=case_reference,
            title=title,
            report=report,
            note=note,
            validation_error=validation_error,
        )