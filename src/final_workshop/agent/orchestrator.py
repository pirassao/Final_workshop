
import re

from .intent import Intent, recognize_intent
from .conversation import ConversationManager, PendingActionType
from ..services.case_client import (
    CaseClient,
    CaseServiceError,
    CaseServiceTimeout,
)


class Orchestrator:
    def __init__(
        self,
        case_client: CaseClient,
        conversation_manager: ConversationManager,
    ):
        self.case_client = case_client
        self.conversation_manager = conversation_manager

    def handle_message(self, conversation_id: str, message: str) -> str:
        result = recognize_intent(message)
        intent = result.intent

        if intent == Intent.CONFIRM:
            return self._confirm(conversation_id)

        if intent == Intent.CANCEL:
            return self._cancel(conversation_id)

        # Never silently replace an action awaiting confirmation.
        pending = self.conversation_manager.get_pending_action(conversation_id)
        if pending is not None:
            return (
                "There is already an action awaiting confirmation. "
                "Please reply 'confirm' to save it or 'cancel' to discard it."
            )

        try:
            if intent == Intent.CHECK_REPAIR_STATUS:
                return self._check_repair_status(message)

            if intent == Intent.REPORT_NEW_REPAIR:
                return self._prepare_new_case(conversation_id, message)

            if intent == Intent.ADD_FOLLOW_UP:
                return self._prepare_follow_up(conversation_id, message)

            if intent == Intent.POLICY_QUESTION:
                return (
                    "This is a policy question. The policy document retrieval "
                    "component has not yet been connected."
                )

            return (
                "I could not identify the request. You can ask me to check "
                "a repair, report a new repair, add a follow-up note, "
                "or ask a policy question."
            )

        except CaseServiceError as exc:
            if exc.status_code == 503:
                return "The case service is currently unavailable. I cannot verify case information right now."
            if exc.status_code == 401:
                return "The case service rejected its credentials. Please contact the system administrator."
            return f"I could not complete the case lookup: {exc}"

        except CaseServiceTimeout:
            return "The case service request timed out. I cannot verify the result. Please try again later."

    def _find_case(self, message: str, cases: list[dict]) -> dict | None:
        normalized = message.lower()

        for case in cases:
            reference = case["case_reference"]
            if reference.lower() in normalized:
                return case

        return None

    def _check_repair_status(self, message: str) -> str:
        cases = self.case_client.list_cases()
        case_summary = self._find_case(message, cases)

        if case_summary is None:
            available = "\n".join(
                f"- {case['case_reference']}: {case['title']} "
                f"(status: {case['status']})"
                for case in cases
            )

            if not available:
                return "There are currently no cases in the case service."

            return (
                "Please specify the case reference so I can check the correct record.\n\n"
                f"Available cases:\n{available}"
            )

        case = self.case_client.get_case(case_summary["case_reference"])

        observations = case.get("observations", [])
        observation_text = (
            "\n".join(f"- {item}" for item in observations)
            if observations
            else "No observations recorded."
        )

        return (
            f"Case: {case['case_reference']}\n"
            f"Title: {case['title']}\n"
            f"Status: {case['status']}\n"
            f"Observations:\n{observation_text}\n\n"
            "The case status and observations are shown as recorded. "
            "An inspection does not by itself confirm that a repair is complete."
        )

    def _prepare_new_case(
        self,
        conversation_id: str,
        message: str,
    ) -> str:
        match = re.search(
            r"Title:\s*(.*?)\s*\|\s*Report:\s*(.+)$",
            message,
            flags=re.IGNORECASE | re.DOTALL,
        )

        if not match:
            return (
                "To prepare a new repair case, use this format:\n"
                "Report repair | Title: [short title] | Report: [description]"
            )

        title = match.group(1).strip()
        report = match.group(2).strip()

        if not title or not report:
            return "Both a case title and a report description are required."

        action = self.conversation_manager.set_pending_action(
            conversation_id,
            PendingActionType.CREATE_CASE,
            {"title": title, "report": report},
        )

        return (
            "Please review the new repair case before saving it.\n\n"
            f"Title: {title}\n"
            f"Report: {report}\n\n"
            "Nothing has been recorded yet. Reply 'confirm' to save "
            "this case or 'cancel' to discard it."
        )

    def _prepare_follow_up(
        self,
        conversation_id: str,
        message: str,
    ) -> str:
        match = re.search(
            r"\bto\s+(.+?)\s*:\s*(.+)$",
            message,
            flags=re.IGNORECASE | re.DOTALL,
        )

        if not match:
            return (
                "To prepare an internal follow-up note, use this format:\n"
                "Add a follow-up to [case reference]: [note]"
            )

        requested_reference = match.group(1).strip()
        note = match.group(2).strip()

        cases = self.case_client.list_cases()
        case = next(
            (
                item for item in cases
                if item["case_reference"].lower() == requested_reference.lower()
            ),
            None,
        )

        if case is None:
            return (
                f"I could not find case '{requested_reference}'. "
                "Please check the case reference using the case list."
            )

        # Verify the full case record exists before preparing the note.
        full_case = self.case_client.get_case(case["case_reference"])

        if not note:
            return "The follow-up note cannot be empty."

        action = self.conversation_manager.set_pending_action(
            conversation_id,
            PendingActionType.ADD_FOLLOW_UP,
            {
                "case_reference": full_case["case_reference"],
                "note": note,
            },
        )

        return (
            "Please review the internal follow-up note before saving it.\n\n"
            f"Case reference: {full_case['case_reference']}\n"
            f"Case title: {full_case['title']}\n"
            f"Note: {note}\n\n"
            "Nothing has been recorded yet. Reply 'confirm' to save "
            "this note or 'cancel' to discard it."
        )

    
    def _confirm(self, conversation_id: str) -> str:
        action = self.conversation_manager.get_pending_action(conversation_id)

        if action is None:
            return "There is no action awaiting confirmation."

        try:
            if action.action_type == PendingActionType.CREATE_CASE:
                saved_case = self.case_client.create_case(
                    title=action.payload["title"],
                    report=action.payload["report"],
                )

                # Clear only after a successful response.
                self.conversation_manager.clear_pending_action(conversation_id)

                return (
                    "The repair case was successfully saved.\n"
                    f"Case reference: {saved_case['case_reference']}\n"
                    f"Title: {saved_case['title']}\n"
                    f"Status: {saved_case['status']}\n\n"
                    "Saving this case does not book a visit or notify the resident."
                )

            if action.action_type == PendingActionType.ADD_FOLLOW_UP:
                saved_note = self.case_client.add_follow_up(
                    case_reference=action.payload["case_reference"],
                    note=action.payload["note"],
                )

                # Clear only after a successful response.
                self.conversation_manager.clear_pending_action(conversation_id)

                return (
                    "The follow-up note was successfully saved.\n"
                    f"Case reference: {saved_note['case_reference']}\n"
                    f"Follow-up ID: {saved_note['follow_up_id']}\n"
                    f"Note: {saved_note['note']}\n\n"
                    "Saving this note does not book a visit or notify the resident."
                )

            return "The pending action type is not supported."

        except CaseServiceTimeout:
            # The write may have succeeded. Do not retain it for another confirm.
            self.conversation_manager.clear_pending_action(conversation_id)

            return (
                "The write request timed out. It may or may not have been saved. "
                "Do not submit it again yet. First, check the case list or case "
                "details to establish whether the write succeeded."
            )

        except CaseServiceError as exc:
            if exc.status_code in {401, 404, 422, 503}:
                # These errors are returned before the dummy service performs
                # the write. Keep the pending action for recovery or cancellation.
                if exc.status_code == 503:
                    return (
                        "The case service is unavailable. Nothing was saved. "
                        "The proposed action is still awaiting confirmation. "
                        "You can try again when the service is available, or cancel it."
                    )

                return (
                    f"The case service rejected the write: {exc} "
                    "The proposed action is still pending. You can cancel it."
                )

            # An unexpected server error may have occurred after the write.
            self.conversation_manager.clear_pending_action(conversation_id)
            return (
                f"The case service returned an unexpected error: {exc} "
                "The write outcome is uncertain. Check the records before "
                "attempting another write."
            )


    def _cancel(self, conversation_id: str) -> str:
        action = self.conversation_manager.get_pending_action(conversation_id)

        if action is None:
            return "There is no action awaiting cancellation."

        self.conversation_manager.clear_pending_action(conversation_id)

        return (
            "The pending action has been cancelled. "
            "No case or follow-up note was saved."
        )
