
from unittest.mock import Mock

from final_workshop.agent.orchestrator import Orchestrator
from final_workshop.agent.conversation import (
    ConversationManager,
    PendingActionType,
)
from final_workshop.services.case_client import CaseServiceTimeout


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
