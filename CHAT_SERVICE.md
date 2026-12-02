# Chat service guide

This document describes the `POST /chat` endpoint and the components it calls. It is intended as a behavior map before changing or refactoring the service.

## What the endpoint accepts and returns

The route is defined in [src/final_workshop/endpoints/chat.py](src/final_workshop/endpoints/chat.py).

Request:

```json
{"message": "Check the status of CASE-1001"}
```

- `message` must be a string. FastAPI/Pydantic returns HTTP 422 for a missing or incorrectly typed field.
- The route strips surrounding whitespace. An empty result returns HTTP 400 with `Message cannot be empty`.
- There is no route-level maximum message length.
- The response on a handled request is:

```json
{"reply": "...", "citations": []}
```

`citations` is always an empty list; policy-document citations are not currently integrated.

The endpoint reads a `chat_id` cookie. If it is absent, it generates a UUID. It sets the cookie on the response with `HttpOnly` and `SameSite=Lax`; it does not set `Secure`, an expiry, or a domain. The cookie identifies conversation state, not an authenticated user.

## Request path and component roles

1. FastAPI validates the body and invokes `chat()`.
2. The route trims the message, chooses the conversation ID, and calls `Orchestrator.handle_message()`.
3. `get_orchestrator()` in [src/final_workshop/dependencies.py](src/final_workshop/dependencies.py) constructs an orchestrator for that request. It uses shared app-state dependencies created in [src/final_workshop/serve.py](src/final_workshop/serve.py): the case client, LLM client/intent recognizer, and conversation manager.
4. The orchestrator coordinates classification, clarification, reads, and confirmation-gated writes. The endpoint returns its reply in JSON.

The configuration values used by the clients come from [src/final_workshop/config.py](src/final_workshop/config.py). This guide does not inspect `.env`.

## Supported workflows

Intent classification is performed by `LLMIntentRecognizer` in [src/final_workshop/agent/llm_intent.py](src/final_workshop/agent/llm_intent.py). It asks the configured LLM for a schema-constrained JSON result and validates the extracted fields. Its supported classifications are:

| Request type | Behavior |
| --- | --- |
| Check repair status | Lists cases, matches the reference without regard to case, then fetches the full case and returns its title, status, and observations. If the reference is missing, asks for it. |
| Report a new repair | Collects a title and report (through follow-up turns if needed), presents the proposed values, and waits for confirmation before creating the case. |
| Add a follow-up | Finds and fetches the referenced case, presents the internal note for review, and waits for confirmation before saving it. |
| Policy question | Returns a message saying policy retrieval is not connected. It does not search the policy documents. |
| Unknown request | Explains that it could not identify the request and lists the supported request types. |

The LLM prompt directs extraction to use only information explicitly provided by the staff member. New repair titles are not supposed to be inferred from descriptions. Validation limits are 120 characters for a title, 2,000 for a repair report, and 1,000 for a follow-up note.

For status checks, the returned record is presented as recorded. The reply explicitly warns that an inspection or status display does not itself establish that a repair is complete.

## Conversation and confirmation behavior

The workflow is implemented in [src/final_workshop/agent/orchestrator.py](src/final_workshop/agent/orchestrator.py), with state stored by [src/final_workshop/agent/conversation.py](src/final_workshop/agent/conversation.py).

- Exact, case-insensitive standalone messages `confirm`, `yes, confirm`, and `confirm it` confirm a pending write. `cancel`, `no, cancel`, and `cancel it` cancel a pending write or clarification.
- Confirmation/cancellation are handled before intent classification. Other messages are blocked while a write is pending; the user must confirm or cancel first.
- When a clarification is pending, the next message is treated as the requested field/reference, not classified as a new request.
- Preparing a new case or follow-up does not write to the case service. Only an explicit confirmation invokes the write.
- The intent recognizer also recognizes standalone `yes` and `no`, but the orchestrator does not handle those intent values as confirmation/cancellation. Use the exact commands above.
- Canceling a clarification clears its stored input. Canceling a proposed action discards it without a case-service write.

## Multi-turn conversation and comparison with ChatGPT

The service supports a limited kind of multi-turn exchange, but it is not a general conversational assistant. When information is missing for a supported task, the orchestrator stores a specific `AwaitingInput` state and asks for that field. The next message is then treated directly as the requested case reference, repair report, or title. Once the required fields are collected, it presents a proposal and waits for an explicit confirmation before writing.

This makes the interaction feel conversational for a few guided steps, but differs from a friendly, general-purpose service like ChatGPT in important ways:

- The LLM is used to classify a new message and extract structured fields; it does not generate an open-ended conversational response. Most replies are fixed strings assembled by the orchestrator.
- It does not retain or send a conversation transcript to the LLM. Outside the currently pending clarification or action, earlier turns do not inform later replies.
- Clarification is a small, predetermined workflow, not an open-ended dialogue. Because the next message is consumed as the requested field, an unrelated question or correction may be treated as that field rather than answered or used to revise the request.
- It does not ask follow-up questions to resolve arbitrary ambiguity, explain its reasoning, or support general topics. It handles a small set of repair-related intents; policy questions currently receive a placeholder response.
- It does not provide free-form empathy, summaries, or tailored explanations. Replies are primarily operational: request a field, show a proposed write, report a result, or explain a service error.

In short, this is a task-oriented, stateful workflow with a language-based front end—not a general chat service with persistent conversational understanding. A refactor toward a more natural experience would need deliberate conversation-history handling and rules for interruption, correction, and returning to a pending task, while preserving the explicit confirmation gate for writes.

## Case-service calls and failures

The orchestrator uses [src/final_workshop/services/case_client.py](src/final_workshop/services/case_client.py). It makes synchronous HTTP requests to list/read cases, create cases, and add follow-ups. The client timeout is 10 seconds; it does not automatically retry. The LLM client in [src/final_workshop/services/llm_client.py](src/final_workshop/services/llm_client.py) uses a 45-second timeout and disables automatic retries.

- If intent recognition raises a runtime error (for example, provider failure or invalid structured output), the endpoint returns a user-facing unavailable message and says no case data was changed.
- Case-service failures for reads are converted into replies for common unavailable/authentication errors, timeouts, and other service errors.
- A timeout or unexpected server error during a write has an uncertain outcome. The pending action is cleared to prevent an accidental repeat; the reply advises checking the records before trying again.
- A `401`, `404`, `422`, or `503` during confirmation keeps the proposal pending. In particular, a `503` reply says nothing was saved and allows a later retry or cancellation.
- Most orchestration/service failures are returned as a normal chat reply (HTTP 200), not as an HTTP error. Empty input and request validation are exceptions.

## Abilities and limitations to keep in mind when refactoring

- **State is process-local and in-memory.** `ConversationManager` stores pending actions and clarification values in a Python dictionary. A restart loses them; multiple workers/instances do not share them. The manager has no expiry or cleanup for old conversation IDs.
- **The cookie is not identity or authorization.** A client can supply a `chat_id`; the endpoint does not authenticate it or bind it to a user. Do not treat possession of the cookie as permission to access private data.
- **There is no full chat transcript.** Only pending action/clarification state is retained; previous messages are not conversational context for the LLM.
- **The flow is mostly LLM-dependent for new requests.** Except for confirmation/cancellation and pending clarifications, a new message requires structured LLM classification. The currently available deterministic `recognize_intent()` helper in [src/final_workshop/agent/intent.py](src/final_workshop/agent/intent.py) is not what the endpoint's orchestrator uses.
- **Policy support is a placeholder.** The reply says retrieval is disconnected and citations remain empty, even though policy-related components exist elsewhere in the project.
- **Calls are synchronous.** The route performs provider and case-service work inline, so request latency includes those network calls. There is no streaming response.
- **The endpoint has no output schema or message-size cap of its own.** Field validation for extracted case data occurs in the recognizer/orchestrator; behavior for oversized input can therefore include an LLM call before a field-specific limit is applied.
- **Case writes have no idempotency key.** The confirmation flow avoids automatic retry after uncertain outcomes, but clients/operators must check records before resubmitting after a timeout or unexpected server error.

## Useful code and tests

- Route and request model: [src/final_workshop/endpoints/chat.py](src/final_workshop/endpoints/chat.py)
- Workflow and state transitions: [src/final_workshop/agent/orchestrator.py](src/final_workshop/agent/orchestrator.py)
- In-memory conversation state: [src/final_workshop/agent/conversation.py](src/final_workshop/agent/conversation.py)
- LLM intent schema and validation: [src/final_workshop/agent/llm_intent.py](src/final_workshop/agent/llm_intent.py)
- Case-service API wrapper: [src/final_workshop/services/case_client.py](src/final_workshop/services/case_client.py)
- End-to-end workflow examples: [tests/test_chat_workflows.py](tests/test_chat_workflows.py)
- Orchestrator state/error behavior: [tests/test_orchestrator.py](tests/test_orchestrator.py)
