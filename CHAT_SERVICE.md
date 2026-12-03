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
4. The orchestrator coordinates conversation history, classification, clarification, reads, and confirmation-gated writes. The endpoint returns its reply in JSON.

The configuration values used by the clients come from [src/final_workshop/config.py](src/final_workshop/config.py). This guide does not inspect `.env`.

## Supported workflows

Intent classification is performed by `LLMIntentRecognizer` in [src/final_workshop/agent/llm_intent.py](src/final_workshop/agent/llm_intent.py). It asks the configured LLM for a schema-constrained JSON result and validates the extracted fields. Recent turns are included to resolve references and follow-ups. Its supported classifications are:

| Request type | Behavior |
| --- | --- |
| Check repair status | Lists cases, matches the reference without regard to case, then fetches the full case and returns its title, status, and observations. If the reference is missing, asks for it. |
| Report a new repair | Collects a title and report (through follow-up turns if needed), presents the proposed values, and waits for confirmation before creating the case. |
| Add a follow-up | Finds and fetches the referenced case, presents the internal note for review, and waits for confirmation before saving it. |
| Policy question | Returns a message saying policy retrieval is not connected. It does not search the policy documents. |
| General chat / unknown request | Generates a friendly conversational reply using recent turns. It does not access case records or take actions; case work still uses the explicit workflows above. |

The LLM prompt directs extraction to use only information explicitly provided by the staff member. New repair titles are not supposed to be inferred from descriptions. Validation limits are 120 characters for a title, 2,000 for a repair report, and 1,000 for a follow-up note.

For status checks, the returned record is presented as recorded. The reply explicitly warns that an inspection or status display does not itself establish that a repair is complete.

## Conversation and confirmation behavior

The workflow is implemented in [src/final_workshop/agent/orchestrator.py](src/final_workshop/agent/orchestrator.py), with state stored by [src/final_workshop/agent/conversation.py](src/final_workshop/agent/conversation.py).

- Exact, case-insensitive standalone messages `confirm`, `yes, confirm`, and `confirm it` confirm a pending write. `cancel`, `no, cancel`, and `cancel it` cancel a pending write or clarification.
- Confirmation/cancellation are handled before intent classification. Other messages are blocked while a write is pending; the user must confirm or cancel first.
- When a clarification is pending, the next message is treated as the requested field/reference, not classified as a new request. An unrelated question or correction may therefore be consumed as that field.
- Preparing a new case or follow-up does not write to the case service. Only an explicit confirmation invokes the write.
- The intent recognizer also recognizes standalone `yes` and `no`, but the orchestrator does not handle those intent values as confirmation/cancellation. Use the exact commands above.
- Canceling a clarification clears its stored input. Canceling a proposed action discards it without a case-service write.

## Multi-turn conversation and comparison with ChatGPT

The service now keeps a bounded history of recent user and assistant messages per `chat_id`. It sends that context to the LLM both when classifying a new request and when generating a general conversational reply. For missing fields in a supported case workflow, it still uses explicit `AwaitingInput` states; the next message is consumed as that requested field. Writes still require the existing explicit confirmation.

This makes ordinary conversation more natural than the original task-only flow: the assistant can respond conversationally and use recent turns to understand references. It is still much more limited than ChatGPT:

- The LLM does not have tools or direct access to case data. Reads and writes remain orchestrator-controlled; model-generated replies must not claim an action happened.
- Policy questions still return a fixed placeholder. There is no document retrieval, and citations remain empty.
- A pending clarification still consumes the next message as a field, so interruption and correction handling are limited.
- Conversation context is only the latest 20 messages, held in process memory. It is lost on restart and is not shared across workers or instances.
- It has no durable user profile, cross-conversation memory, streaming, or general-purpose tool use.

The LLM prompt text is separated into [src/final_workshop/prompts/](src/final_workshop/prompts/) rather than embedded in the recognizer. The client continues to use the configured model and base URL through the OpenAI-compatible chat-completions API. For a future vLLM deployment, the serving setup must support that API and the `json_schema` response format used for intent extraction; prompt wording itself is provider-independent.

## Case-service calls and failures

The orchestrator uses [src/final_workshop/services/case_client.py](src/final_workshop/services/case_client.py). It makes synchronous HTTP requests to list/read cases, create cases, and add follow-ups. The client timeout is 10 seconds; it does not automatically retry. The LLM client in [src/final_workshop/services/llm_client.py](src/final_workshop/services/llm_client.py) uses a 45-second timeout and disables automatic retries.

- If intent recognition raises a runtime error (for example, provider failure or invalid structured output), the endpoint returns a user-facing unavailable message and says no case data was changed.
- Case-service failures for reads are converted into replies for common unavailable/authentication errors, timeouts, and other service errors.
- A timeout or unexpected server error during a write has an uncertain outcome. The pending action is cleared to prevent an accidental repeat; the reply advises checking the records before trying again.
- A `401`, `404`, `422`, or `503` during confirmation keeps the proposal pending. In particular, a `503` reply says nothing was saved and allows a later retry or cancellation.
- Most orchestration/service failures are returned as a normal chat reply (HTTP 200), not as an HTTP error. Empty input and request validation are exceptions.

## Abilities and limitations to keep in mind when refactoring

- **State is process-local and in-memory.** `ConversationManager` stores pending actions, clarification values, and bounded recent history in a Python dictionary. A restart loses them; multiple workers/instances do not share them. The manager has no expiry or cleanup for old conversation IDs.
- **The cookie is not identity or authorization.** A client can supply a `chat_id`; the endpoint does not authenticate it or bind it to a user. Do not treat possession of the cookie as permission to access private data.
- **Conversation memory is bounded and ephemeral.** The latest 20 messages are retained in the process-local conversation manager and sent to the LLM. Restarting or routing to a different worker loses that context.
- **New messages depend on LLM classification.** Except for confirmation/cancellation and pending clarifications, a new message requires structured LLM classification. The deterministic `recognize_intent()` helper in [src/final_workshop/agent/intent.py](src/final_workshop/agent/intent.py) is not what the endpoint's orchestrator uses.
- **Policy support is a placeholder.** The reply says retrieval is disconnected and citations remain empty, even though policy-related components exist elsewhere in the project.
- **Calls are synchronous.** The route performs provider and case-service work inline, so request latency includes those network calls. There is no streaming response.
- **The endpoint has no output schema or message-size cap of its own.** Field validation for extracted case data occurs in the recognizer/orchestrator; behavior for oversized input can therefore include an LLM call before a field-specific limit is applied.
- **Case writes have no idempotency key.** The confirmation flow avoids automatic retry after uncertain outcomes, but clients/operators must check records before resubmitting after a timeout or unexpected server error.

## Useful code and tests

- Route and request model: [src/final_workshop/endpoints/chat.py](src/final_workshop/endpoints/chat.py)
- Workflow and state transitions: [src/final_workshop/agent/orchestrator.py](src/final_workshop/agent/orchestrator.py)
- In-memory conversation state: [src/final_workshop/agent/conversation.py](src/final_workshop/agent/conversation.py)
- LLM intent schema and validation: [src/final_workshop/agent/llm_intent.py](src/final_workshop/agent/llm_intent.py)
- Provider-independent prompt text: [src/final_workshop/prompts/](src/final_workshop/prompts/)
- Case-service API wrapper: [src/final_workshop/services/case_client.py](src/final_workshop/services/case_client.py)
- End-to-end workflow examples: [tests/test_chat_workflows.py](tests/test_chat_workflows.py)
- Orchestrator state/error behavior: [tests/test_orchestrator.py](tests/test_orchestrator.py)
