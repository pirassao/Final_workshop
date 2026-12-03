from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Literal, TypedDict
from uuid import uuid4


MAX_HISTORY_MESSAGES = 20


class ConversationMessage(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class PendingActionType(str, Enum):
    CREATE_CASE = "create_case"
    ADD_FOLLOW_UP = "add_follow_up"


class AwaitingInput(str, Enum):
    CASE_REFERENCE_FOR_STATUS = "case_reference_for_status"
    REPAIR_REPORT = "repair_report"
    REPAIR_TITLE = "repair_title"


@dataclass
class PendingAction:
    action_id: str
    action_type: PendingActionType
    payload: dict[str, Any]


@dataclass
class ConversationState:
    pending_action: PendingAction | None = None
    awaiting_input: AwaitingInput | None = None
    awaiting_payload: dict[str, Any] = field(default_factory=dict)
    history: list[ConversationMessage] = field(default_factory=list)


class ConversationManager:
    """
    Keeps recent messages, pending actions, and clarification requests
    for individual conversations.

    No case-service writes happen in this module.
    """

    def __init__(self):
        self.conversations: dict[str, ConversationState] = {}

    def get_state(self, conversation_id: str) -> ConversationState:
        if conversation_id not in self.conversations:
            self.conversations[conversation_id] = ConversationState()

        return self.conversations[conversation_id]

    def set_pending_action(
        self,
        conversation_id: str,
        action_type: PendingActionType,
        payload: dict[str, Any],
    ) -> PendingAction:
        state = self.get_state(conversation_id)

        if state.pending_action is not None:
            raise ValueError(
                "There is already an action awaiting confirmation. "
                "Confirm or cancel it first."
            )

        action = PendingAction(
            action_id=str(uuid4()),
            action_type=action_type,
            payload=payload.copy(),
        )

        state.pending_action = action
        return action

    def get_pending_action(
        self,
        conversation_id: str,
    ) -> PendingAction | None:
        return self.get_state(conversation_id).pending_action

    def clear_pending_action(self, conversation_id: str) -> None:
        state = self.get_state(conversation_id)
        state.pending_action = None

    def set_awaiting_input(
        self,
        conversation_id: str,
        awaiting_input: AwaitingInput,
        payload: dict[str, Any] | None = None,
    ) -> None:
        state = self.get_state(conversation_id)
        state.awaiting_input = awaiting_input
        state.awaiting_payload = (payload or {}).copy()

    def get_awaiting_input(
        self,
        conversation_id: str,
    ) -> AwaitingInput | None:
        return self.get_state(conversation_id).awaiting_input

    def get_awaiting_payload(
        self,
        conversation_id: str,
    ) -> dict[str, Any]:
        return self.get_state(conversation_id).awaiting_payload.copy()

    def clear_awaiting_input(self, conversation_id: str) -> None:
        state = self.get_state(conversation_id)
        state.awaiting_input = None
        state.awaiting_payload = {}

    def get_history(self, conversation_id: str) -> list[ConversationMessage]:
        return [
            message.copy()
            for message in self.get_state(conversation_id).history
        ]

    def add_message(
        self,
        conversation_id: str,
        role: Literal["user", "assistant"],
        content: str,
    ) -> None:
        state = self.get_state(conversation_id)
        state.history.append({"role": role, "content": content})
        del state.history[:-MAX_HISTORY_MESSAGES]
