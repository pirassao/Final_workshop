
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

A request to check whether a repair is finished or completed is
check_repair_status, even if the message is phrased as a question.

A request to record a new repair is report_new_repair.
A request to add an internal note to an existing case is add_follow_up.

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

        return IntentResult(
            intent=Intent(result["intent"]),
            original_message=message,
            case_reference=result["case_reference"],
            title=result["title"],
            report=result["report"],
            note=result["note"],
        )
