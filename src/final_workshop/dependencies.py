
from fastapi import Request

from .agent.conversation import ConversationManager
from .agent.orchestrator import Orchestrator
from .agent.llm_intent import LLMIntentRecognizer
from .services.case_client import CaseClient


def get_case_client(request: Request) -> CaseClient:
    return request.app.state.case_client


def get_conversation_manager(request: Request) -> ConversationManager:
    return request.app.state.conversation_manager


def get_intent_recognizer(request: Request) -> LLMIntentRecognizer:
    return request.app.state.intent_recognizer


def get_orchestrator(request: Request) -> Orchestrator:
    return Orchestrator(
        case_client=get_case_client(request),
        conversation_manager=get_conversation_manager(request),
        intent_recognizer=get_intent_recognizer(request),
        policy_retriever=request.app.state.policy_retriever,
    )
