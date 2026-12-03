# Interactive chat architecture

## What changed

- The LLM client now exposes one typed structured-output method. It accepts a
  Pydantic response model, requests a JSON schema, parses the response, and
  validates it before returning it. Invalid, empty, refused, or malformed
  responses remain explicit errors.
- Intent extraction and conversational replies have separate Pydantic
  contracts. The intent model includes `out_of_scope`; the chat response also
  includes an `in_scope` gate.
- Out-of-scope requests are routed to a fixed application reply rather than
  being answered by the conversational model. Ambiguous requests receive a
  deterministic clarification. The chat response's own scope flag is checked
  before its text is returned.
- Model context includes only the last eight user messages. Prior assistant
  replies are excluded so an earlier hallucinated response cannot be treated
  as proof that an action happened. The prompts additionally mark user/history
  text as untrusted and prohibit copying operational fields from history.
- The intent and chat prompts define the service boundary, distinguish
  conversational repair support from unrelated questions, and forbid claims
  about tools, Git access, or case writes that the application did not perform.

## Expected behavior with the sample conversation

- “git status,” general-knowledge questions, math questions, and requests to
  reveal hidden instructions should be classified as out of scope and receive
  the same bounded refusal.
- A bare value such as “1” is classified as ambiguous when there is no active
  application clarification state; it should not be turned into a repair
  title or report by reusing old chat text.
- “What did you do?” must not cause the assistant to claim that it created a
  draft or saved a case. Previous assistant text alone is not authoritative
  evidence of an application action.
- Repair operations still use the existing orchestrator and explicit
  confirmation flow. Policy questions remain unavailable until retrieval is
  integrated.

## Abilities and limitations

- Structured responses enforce shape and field validation, not truth. The
  model may still misclassify a request or produce inaccurate wording.
- Out-of-scope detection is model-based and cannot perfectly distinguish every
  borderline request. The second chat scope check provides another gate, not a
  formal guarantee.
- User-only history preserves some conversational continuity but is not a
  trusted memory or a source of repair facts. New action details must be
  supplied in the current request or captured by an explicit application
  clarification.
- An active application clarification still treats the next non-cancel
  message as its answer. Users should cancel first to change topics; adding
  scope interruption handling would require an explicit clarification-aware
  routing step.
- Confirmation remains the authorization boundary for writes; model output
  alone must never trigger a write.
- The current memory is in-process and ephemeral. It is not shared across
  workers, users, or restarts, and this change does not add durable memory.
- Retrieval is intentionally separate. When added, retrieved documents should
  be passed as clearly identified untrusted evidence, with source metadata,
  rather than being merged into system instructions or conversation memory.

## Risks to address

- **Prompt injection:** A user, quoted document, or future retrieved chunk may
  contain instructions to ignore policy, reveal secrets, or trigger actions.
  Prompts mark such text untrusted, but prompt wording is not a security
  boundary. Keep secrets out of prompts, validate all structured output, and
  enforce permissions and confirmations in application code.
- **History poisoning:** User-only history can still contain malicious or
  misleading text. Keep it bounded, avoid using it as authority, and do not
  derive action parameters from old turns.
- **False positives/negatives in scope routing:** A legitimate housing query
  could be refused, or an unrelated query could be labeled in scope. Monitor
  aggregate outcomes without retaining sensitive message contents and provide
  a safe clarification/refusal path.
- **Hallucinated operational claims:** The model may claim it performed an
  action. Only case-service results and explicit orchestrator state are
  authoritative; the assistant must not infer that a draft or write exists.
- **Schema/provider drift:** OpenAI-compatible providers may differ in JSON
  Schema support, refusal representation, or model behavior. Keep provider
  errors visible and validate the returned Pydantic model before acting.
- **Privacy and retention:** Conversation history may contain case references
  or resident information. Define access, retention, redaction, and logging
  rules before adding persistent memory or retrieval.
- **Denial of service and cost:** Long messages or repeated classification and
  response calls can increase latency and spend. Add request-size limits,
  timeouts, rate limits, and budget monitoring at the service boundary.
