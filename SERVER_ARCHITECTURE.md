# Assistant and case-service servers

This guide explains the two FastAPI applications and how to point the assistant at a different case API.

## What each server does

### Assistant API: `src/final_workshop/serve.py`

`serve.py` defines the main application object, `app`. It is the service used by the CLI or a web client. It exposes `/health`, `/chat`, `/upload`, and `/cases`.

During application startup, its lifespan handler creates:

- A `CaseClient`, which sends HTTP requests to the configured case-service URL.
- An LLM client and intent recognizer for chat.
- A conversation manager for pending clarifications, actions, and conversation state.

These are shared through `app.state` and closed when the application shuts down. The `/cases` routes are a facade: they call `CaseClient` and relay case data or errors. The assistant server does not start or import the dummy case server.

### Dummy case API: `dummy_case_service/main.py`

`main.py` defines a separate FastAPI application object, also named `app`. It implements the case API for development and demonstrations:

- `GET /cases` lists case summaries.
- `GET /cases/{case_reference}` returns a full case.
- `POST /cases` creates a case from a title and report.
- `POST /cases/{case_reference}/follow-ups` adds an internal note.

It checks the `Authorization: Bearer ...` header and can simulate unavailability with `DUMMY_CASE_SERVICE_UNAVAILABLE=true`. Its sample cases are held in the imported Python dictionary from `dummy_case_service/data.py`, not a database; writes are lost when the process restarts. If `CASE_SERVICE_TOKEN` is not set for this server, it uses the development-only fallback `development-token`.

## How requests flow

```text
CLI or another client
        |
        | POST /chat (and optionally /cases)
        v
Assistant API: serve.py
        |
        | CaseClient HTTP request with bearer token
        v
Dummy case API: dummy_case_service/main.py
        |
        v
In-memory sample case data
```

The two applications are separate processes and can run on different ports. For example, from the project environment:

```bash
uv run uvicorn dummy_case_service.main:app --host 127.0.0.1 --port 8001
uv run uvicorn final_workshop.serve:app --host 127.0.0.1 --port 8000
```

Configure the assistant's `CASE_SERVICE_URL` so appending `/cases` reaches the dummy server (for this example, `http://127.0.0.1:8001`). Set the same `CASE_SERVICE_TOKEN` for both processes. The token must match the value expected by the case server; the assistant sends it as a bearer token. Do not commit real tokens.

The assistant's own `/cases` routes and the case API's `/cases` routes have the same paths but different hosts/ports: the former call the latter through `CaseClient`.

## Replacing the dummy API with a real case API

In most cases, do not replace `dummy_case_service/main.py` or change `serve.py`. Keep the assistant's `CaseClient` integration point and point it at the real service:

1. Obtain the real API's base URL, required authentication method, route prefix, and request/response formats.
2. Set `CASE_SERVICE_URL` to the base URL such that the client's appended paths resolve to the real routes. The client currently appends `/cases`, `/cases/{case_reference}`, and `/cases/{case_reference}/follow-ups`.
3. Set `CASE_SERVICE_TOKEN` to the credential expected by that API. The current client sends `Authorization: Bearer <token>`. Store the value in the deployment's secret/environment configuration, not in source control.
4. Check that the real API provides the operations and data shapes below. The assistant uses at least:

   | Operation | Request | Data the assistant expects |
   | --- | --- | --- |
   | `GET /cases` | No body | A list whose entries have `case_reference`, `title`, and `status` |
   | `GET /cases/{case_reference}` | No body | A case with `case_reference`, `title`, `status`, and `observations` (other fields may also be present) |
   | `POST /cases` | `{"title": "...", "report": "..."}` | Created case including `case_reference`, `title`, and `status` |
   | `POST /cases/{case_reference}/follow-ups` | `{"note": "..."}` | Created note including `case_reference`, `follow_up_id`, and `note` |

5. If the real API has different paths, authentication, or schemas, adapt `src/final_workshop/services/case_client.py` to translate between the assistant's existing operations and the real API. Keep the public methods `list_cases`, `get_case`, `create_case`, and `add_follow_up` stable where possible; that avoids coupling the orchestrator and endpoints to vendor-specific details. Only create a separate adapter/client if the real integration needs meaningfully different behavior.
6. Preserve error handling for authentication failures, missing cases, validation errors, service unavailability, and timeouts. The client uses a 10-second timeout and does not retry automatically. A write timeout can have an uncertain outcome, so check the real records before resubmitting. Prefer an idempotency mechanism if the real API supports one.
7. Run the assistant against the real service in a non-production environment first. Verify reads and each write path, including the returned field names and behavior when the service is unavailable. Use HTTPS and a least-privilege credential in deployed environments.

If the real API implements the expected contract and bearer authentication, changing the two configuration values is sufficient; the dummy server can remain available for local development. If the API differs, the client adapter is the intended place to make that difference explicit.
