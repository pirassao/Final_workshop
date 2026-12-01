
from unittest.mock import Mock

from final_workshop.agent.orchestrator import Orchestrator
from final_workshop.agent.conversation import (
    ConversationManager,
    PendingActionType,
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
