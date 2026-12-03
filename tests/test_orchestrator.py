
from unittest.mock import Mock

from final_workshop.agent.orchestrator import Orchestrator
from final_workshop.agent.intent import Intent
from final_workshop.agent.conversation import (
    ConversationManager,
    PendingActionType,
    AwaitingInput,
)
from final_workshop.services.case_client import (
    CaseServiceError,
    CaseServiceTimeout,
)


def test_confirm_timeout_does_not_retry_write():
    case_client = Mock()
    case_client.create_case.side_effect = CaseServiceTimeout(
        "Request timed out.",
        write_may_have_succeeded=True,
    )

    conversation_manager = ConversationManager()

    conversation_id = "timeout-test"

    conversation_manager.set_pending_action(
        conversation_id,
        PendingActionType.CREATE_CASE,
        {
            "title": "Leaking kitchen tap",
            "report": "The kitchen tap is leaking.",
        },
    )

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=Mock(),
    )

    # First confirmation attempts the write and encounters a timeout.
    first_reply = orchestrator.handle_message(
        conversation_id,
        "confirm",
    )

    assert "may or may not have been saved" in first_reply.lower()
    assert conversation_manager.get_pending_action(conversation_id) is None

    # A second confirmation must not repeat the write.
    second_reply = orchestrator.handle_message(
        conversation_id,
        "confirm",
    )

    assert "no action awaiting confirmation" in second_reply.lower()

    # The case service must have received exactly one write request.
    case_client.create_case.assert_called_once_with(
        title="Leaking kitchen tap",
        report="The kitchen tap is leaking.",
    )


def test_follow_up_timeout_does_not_retry_write():
    case_client = Mock()
    case_client.add_follow_up.side_effect = CaseServiceTimeout(
        "Request timed out.",
        write_may_have_succeeded=True,
    )

    conversation_manager = ConversationManager()
    conversation_id = "follow-up-timeout-test"

    conversation_manager.set_pending_action(
        conversation_id,
        PendingActionType.ADD_FOLLOW_UP,
        {
            "case_reference": "CASE-1001",
            "note": "Please check repair progress.",
        },
    )

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=Mock(),
    )

    first_reply = orchestrator.handle_message(
        conversation_id,
        "confirm",
    )

    assert "may or may not have been saved" in first_reply.lower()
    assert conversation_manager.get_pending_action(conversation_id) is None

    second_reply = orchestrator.handle_message(
        conversation_id,
        "confirm",
    )

    assert "no action awaiting confirmation" in second_reply.lower()

    case_client.add_follow_up.assert_called_once_with(
        case_reference="CASE-1001",
        note="Please check repair progress.",
    )


def test_cancel_pending_follow_up_does_not_save_note():
    case_client = Mock()
    conversation_manager = ConversationManager()
    conversation_id = "cancel-follow-up-test"

    conversation_manager.set_pending_action(
        conversation_id,
        PendingActionType.ADD_FOLLOW_UP,
        {
            "case_reference": "CASE-1001",
            "note": "Please check repair progress.",
        },
    )

    intent_recognizer = Mock()
    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=intent_recognizer,
    )

    reply = orchestrator.handle_message(conversation_id, "cancel")

    assert "cancelled" in reply.lower()
    assert conversation_manager.get_pending_action(conversation_id) is None
    case_client.add_follow_up.assert_not_called()
    intent_recognizer.recognize.assert_not_called()



def test_new_request_does_not_replace_pending_action():
    case_client = Mock()
    conversation_manager = ConversationManager()
    conversation_id = "pending-action-test"

    original_action = conversation_manager.set_pending_action(
        conversation_id,
        PendingActionType.CREATE_CASE,
        {
            "title": "Leaking kitchen tap",
            "report": "The kitchen tap is leaking.",
        },
    )

    intent_recognizer = Mock()

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=intent_recognizer,
    )

    reply = orchestrator.handle_message(
        conversation_id,
        "Please report a damaged entrance door.",
    )

    assert "already an action awaiting confirmation" in reply.lower()

    # The original proposal must remain unchanged.
    pending_action = conversation_manager.get_pending_action(
        conversation_id
    )

    assert pending_action == original_action
    assert pending_action.payload["title"] == "Leaking kitchen tap"
    assert pending_action.payload["report"] == "The kitchen tap is leaking."

    # The new request must not be sent to the intent recognizer.
    intent_recognizer.recognize.assert_not_called()

    # No write should have occurred.
    case_client.create_case.assert_not_called()
    case_client.add_follow_up.assert_not_called()



def test_confirm_503_keeps_pending_action():
    case_client = Mock()
    case_client.create_case.side_effect = CaseServiceError(
        "Case data is currently unavailable.",
        status_code=503,
    )

    conversation_manager = ConversationManager()
    conversation_id = "service-unavailable-test"

    original_action = conversation_manager.set_pending_action(
        conversation_id,
        PendingActionType.CREATE_CASE,
        {
            "title": "Leaking kitchen tap",
            "report": "The kitchen tap is leaking.",
        },
    )

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=Mock(),
    )

    reply = orchestrator.handle_message(
        conversation_id,
        "confirm",
    )

    assert "service is unavailable" in reply.lower()
    assert "nothing was saved" in reply.lower()

    # The proposed action must remain available.
    pending_action = conversation_manager.get_pending_action(
        conversation_id
    )
    assert pending_action == original_action

    # Only one attempt should have been made.
    case_client.create_case.assert_called_once()

    # The staff member must still be able to cancel.
    cancel_reply = orchestrator.handle_message(
        conversation_id,
        "cancel",
    )

    assert "cancel" in cancel_reply.lower()
    assert conversation_manager.get_pending_action(conversation_id) is None

    # Cancellation must not trigger another write.
    case_client.create_case.assert_called_once()


def test_confirm_401_keeps_pending_action():
    case_client = Mock()
    case_client.create_case.side_effect = CaseServiceError(
        "Case service authentication failed.",
        status_code=401,
    )

    conversation_manager = ConversationManager()
    conversation_id = "authentication-error-test"

    original_action = conversation_manager.set_pending_action(
        conversation_id,
        PendingActionType.CREATE_CASE,
        {
            "title": "Leaking kitchen tap",
            "report": "The kitchen tap is leaking.",
        },
    )

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=Mock(),
    )

    reply = orchestrator.handle_message(
        conversation_id,
        "confirm",
    )

    assert "rejected the write" in reply.lower()
    assert conversation_manager.get_pending_action(conversation_id) == original_action

    case_client.create_case.assert_called_once()

    # The staff member can cancel the proposal.
    cancel_reply = orchestrator.handle_message(
        conversation_id,
        "cancel",
    )

    assert "cancel" in cancel_reply.lower()
    assert conversation_manager.get_pending_action(conversation_id) is None

    case_client.create_case.assert_called_once()


def test_confirm_422_keeps_pending_action():
    case_client = Mock()
    case_client.create_case.side_effect = CaseServiceError(
        "The case service rejected the request.",
        status_code=422,
    )

    conversation_manager = ConversationManager()
    conversation_id = "validation-error-test"

    original_action = conversation_manager.set_pending_action(
        conversation_id,
        PendingActionType.CREATE_CASE,
        {
            "title": "Leaking kitchen tap",
            "report": "The kitchen tap is leaking.",
        },
    )

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=Mock(),
    )

    reply = orchestrator.handle_message(
        conversation_id,
        "confirm",
    )

    assert "rejected the write" in reply.lower()
    assert conversation_manager.get_pending_action(conversation_id) == original_action

    case_client.create_case.assert_called_once()

    # The staff member can discard the rejected proposal.
    cancel_reply = orchestrator.handle_message(
        conversation_id,
        "cancel",
    )

    assert "cancel" in cancel_reply.lower()
    assert conversation_manager.get_pending_action(conversation_id) is None

    case_client.create_case.assert_called_once()



def test_confirm_unexpected_server_error_clears_pending_action():
    case_client = Mock()
    case_client.create_case.side_effect = CaseServiceError(
        "Internal server error.",
        status_code=500,
    )

    conversation_manager = ConversationManager()
    conversation_id = "server-error-test"

    conversation_manager.set_pending_action(
        conversation_id,
        PendingActionType.CREATE_CASE,
        {
            "title": "Leaking kitchen tap",
            "report": "The kitchen tap is leaking.",
        },
    )

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=Mock(),
    )

    reply = orchestrator.handle_message(
        conversation_id,
        "confirm",
    )

    assert "unexpected error" in reply.lower()
    assert "outcome is uncertain" in reply.lower()

    # Do not retain an action that could be submitted twice.
    assert conversation_manager.get_pending_action(conversation_id) is None

    # A second confirmation must not repeat the write.
    second_reply = orchestrator.handle_message(
        conversation_id,
        "confirm",
    )

    assert "no action awaiting confirmation" in second_reply.lower()
    case_client.create_case.assert_called_once()


def test_status_check_continues_after_case_reference_clarification():
    case_client = Mock()
    case_client.list_cases.return_value = [
        {
            "case_reference": "CASE-1001",
            "title": "Leaking kitchen tap",
            "status": "repair_pending",
        }
    ]
    case_client.get_case.return_value = {
        "case_reference": "CASE-1001",
        "title": "Leaking kitchen tap",
        "status": "repair_pending",
        "observations": ["Inspection completed; repair not yet confirmed."],
    }

    intent_recognizer = Mock()
    intent_recognizer.recognize.return_value = Mock(
        intent=Intent.CHECK_REPAIR_STATUS,
        case_reference=None,
        validation_error="Please provide the case reference so I can check the repair.",
    )

    conversation_manager = ConversationManager()
    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=intent_recognizer,
    )

    conversation_id = "status-clarification-test"

    first_reply = orchestrator.handle_message(
        conversation_id,
        "Can you check the status of a repair?",
    )

    assert "provide the case reference" in first_reply.lower()
    assert conversation_manager.get_awaiting_input(
        conversation_id
    ) == AwaitingInput.CASE_REFERENCE_FOR_STATUS

    second_reply = orchestrator.handle_message(
        conversation_id,
        "CASE-1001",
    )

    assert "CASE-1001" in second_reply
    assert "repair_pending" in second_reply
    assert "does not by itself confirm" in second_reply

    assert conversation_manager.get_awaiting_input(
        conversation_id
    ) is None

    intent_recognizer.recognize.assert_called_once()
    case_client.get_case.assert_called_once_with("CASE-1001")


def test_cancel_status_clarification():
    conversation_manager = ConversationManager()
    conversation_id = "cancel-clarification-test"

    conversation_manager.set_awaiting_input(
        conversation_id,
        AwaitingInput.CASE_REFERENCE_FOR_STATUS,
    )

    case_client = Mock()
    intent_recognizer = Mock()

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=intent_recognizer,
    )

    reply = orchestrator.handle_message(
        conversation_id,
        "cancel",
    )

    assert "request has been cancelled" in reply.lower()
    assert conversation_manager.get_awaiting_input(
        conversation_id
    ) is None

    case_client.list_cases.assert_not_called()
    intent_recognizer.recognize.assert_not_called()


def test_new_repair_collects_report_and_title_over_multiple_messages():
    case_client = Mock()
    conversation_manager = ConversationManager()
    conversation_id = "new-repair-clarification-test"

    intent_recognizer = Mock()
    intent_recognizer.recognize.return_value = Mock(
        intent=Intent.REPORT_NEW_REPAIR,
        title=None,
        report=None,
        validation_error="Please provide a repair description.",
    )

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=intent_recognizer,
    )

    # First message: neither field is supplied.
    first_reply = orchestrator.handle_message(
        conversation_id,
        "I need to report a new repair.",
    )

    assert "repair description" in first_reply.lower()
    assert conversation_manager.get_awaiting_input(
        conversation_id
    ) == AwaitingInput.REPAIR_REPORT

    # Second message: provide the report.
    second_reply = orchestrator.handle_message(
        conversation_id,
        "The bathroom ceiling is leaking after heavy rain.",
    )

    assert "what title" in second_reply.lower()
    assert conversation_manager.get_awaiting_input(
        conversation_id
    ) == AwaitingInput.REPAIR_TITLE

    # Third message: provide the title.
    third_reply = orchestrator.handle_message(
        conversation_id,
        "Bathroom ceiling leak",
    )

    assert "bathroom ceiling leak" in third_reply.lower()
    assert "the bathroom ceiling is leaking after heavy rain." in third_reply.lower()
    assert "confirm" in third_reply.lower()

    # Both fields must now be held in the pending action.
    pending = conversation_manager.get_pending_action(conversation_id)

    assert pending is not None
    assert pending.action_type == PendingActionType.CREATE_CASE
    assert pending.payload == {
        "title": "Bathroom ceiling leak",
        "report": "The bathroom ceiling is leaking after heavy rain.",
    }

    assert conversation_manager.get_awaiting_input(conversation_id) is None

    # No write is allowed before confirmation.
    case_client.create_case.assert_not_called()


def test_new_repair_with_report_but_missing_title():
    case_client = Mock()
    conversation_manager = ConversationManager()
    conversation_id = "missing-title-test"

    intent_recognizer = Mock()
    intent_recognizer.recognize.return_value = Mock(
        intent=Intent.REPORT_NEW_REPAIR,
        title=None,
        report="The front entrance door does not close properly.",
        validation_error="Please provide a title for the repair case.",
    )

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=intent_recognizer,
    )

    first_reply = orchestrator.handle_message(
        conversation_id,
        "Report that the front entrance door does not close properly.",
    )

    assert "title" in first_reply.lower()
    assert conversation_manager.get_awaiting_input(
        conversation_id
    ) == AwaitingInput.REPAIR_TITLE

    second_reply = orchestrator.handle_message(
        conversation_id,
        "Front entrance door fault",
    )

    assert "front entrance door fault" in second_reply.lower()
    assert "does not close properly" in second_reply.lower()
    assert "confirm" in second_reply.lower()

    pending = conversation_manager.get_pending_action(conversation_id)

    assert pending is not None
    assert pending.payload == {
        "title": "Front entrance door fault",
        "report": "The front entrance door does not close properly.",
    }

    case_client.create_case.assert_not_called()


def test_cancel_new_repair_clarification_does_not_save_case():
    case_client = Mock()
    conversation_manager = ConversationManager()
    conversation_id = "cancel-new-repair-test"

    conversation_manager.set_awaiting_input(
        conversation_id,
        AwaitingInput.REPAIR_REPORT,
        {"title": "Leaking kitchen tap"},
    )

    intent_recognizer = Mock()

    orchestrator = Orchestrator(
        case_client=case_client,
        conversation_manager=conversation_manager,
        intent_recognizer=intent_recognizer,
    )

    reply = orchestrator.handle_message(
        conversation_id,
        "cancel",
    )

    assert "cancelled" in reply.lower()
    assert conversation_manager.get_awaiting_input(conversation_id) is None
    assert conversation_manager.get_awaiting_payload(conversation_id) == {}
    assert conversation_manager.get_pending_action(conversation_id) is None

    intent_recognizer.recognize.assert_not_called()
    case_client.create_case.assert_not_called()