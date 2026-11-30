
from dataclasses import dataclass
from enum import Enum
from typing import Any
from uuid import uuid4


class PendingActionType(str, Enum):
    CREATE_CASE = "create_case"
    ADD_FOLLOW_UP = "add_follow_up"


@dataclass
class PendingAction:
    action_id: str
    action_type: PendingActionType
    payload: dict[str, Any]


@dataclass
class ConversationState:
    pending_action: PendingAction | None = None


class ConversationManager:
    """
    Keeps track of pending actions for individual conversations.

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
