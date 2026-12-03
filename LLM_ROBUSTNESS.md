# LLM intent robustness

## Changes

- Structured intent requests use temperature `0` to reduce variation. This is
  not a guarantee of deterministic output.
- If the model selects `add_follow_up` but omits the note, the recognizer
  recovers it only when the user's message contains an explicit `note: text`
  delimiter. Text after the first colon following “note” is retained, including
  later colons. A warning records that the fallback was used without logging
  the note or other message content.
- The intent prompt tells the model to copy text after an explicit note
  delimiter.
- Focused tests cover the extraction fallback and cancellation with a
  pre-existing pending follow-up, independently of live model output.

## Abilities

- Handles the explicit format “Add a follow-up note to case CASE-1001: Check
  repair progress” when the model returns a null note.
- The recovered value still passes through the existing note length validation
  and confirmation-before-write workflow.
- Messages without an explicit delimiter still receive a clarification
  instead of guessing note contents.
- This behavior is limited to intent extraction and does not perform policy
  lookup, document retrieval, or citation generation.

## Weaknesses and boundaries

- The fallback applies only if the model has already selected
  `add_follow_up`. It does not repair an incorrect intent or missing case
  reference.
- It intentionally supports an explicit delimiter rather than every natural
  language phrasing. Otherwise, automatically guessing where a note begins
  could preserve the wrong text.
- Temperature `0` does not eliminate provider/model variation, and structured
  output guarantees response shape rather than correct semantic extraction.
- The configured model can still be overridden by `LLM_MODEL` in the
  environment; model identity/version should be checked when comparing runs.
- Future retrieval-augmented generation should remain a separate concern:
  document retrieval should supply relevant context/citations, not alter
  follow-up note extraction or confirmation-gated writes.
