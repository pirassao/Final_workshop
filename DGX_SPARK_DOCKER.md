# Docker smoke test on DGX Spark (ARM64)

This is an initial container setup for the assistant API and the Latentia
delivery-pack smoke check. It builds the assistant for Linux ARM64, keeps
runtime configuration outside the image, and persists uploaded documents,
the Qdrant vector index, OCR models, and OCR working files in Docker volumes.

The container does **not** include an LLM or the case service. It calls the
configured remote APIs. Qdrant runs as a separate Docker service on the
private Compose network. It does not automatically use the Spark GPU: OCR uses
the project's current CPU ONNX Runtime setup, and LLM and embedding requests
go to their configured HTTP services.

## What is included

- `Dockerfile` builds the Python 3.12 assistant image and runs it as a
  non-root application process. It includes the document-processing profile
  required by upload and OCR preparation.
- `compose.dgx.yaml` starts both the ARM64 assistant and Qdrant. Qdrant is not
  published on a host port; the assistant reaches it as `qdrant:6333` inside
  the private Compose network. Separate `uploads`, `qdrant`, and `work` volumes
  keep documents, vectors, and OCR files.
- Compose mounts `.env` read-only as a secret. The entrypoint copies the
  settings into a private tmpfs file, loads them, then drops privileges before
  starting the API.
- `POST /documents` responds with `status: "ready"` only after at least one
  chunk has been indexed. An incomplete index returns an error instead of a
  misleading success response.

This is a smoke-test starting point, not a production-hardened deployment.
The host still needs Docker Engine with Compose support, outbound access to
the configured LLM and embedding endpoints, and persistent disk space.

## 1. Prepare the DGX Spark

On the Spark, clone the repository and switch to the branch containing these
changes. Check the machine architecture and Docker:

```sh
uname -m
docker version
docker compose version
```

`uname -m` should report `aarch64` (or `arm64`). Building on the DGX uses its
native architecture and is the recommended path. If building elsewhere, the
Buildx builder must have an ARM64 node or ARM64 emulation (QEMU/binfmt)
configured; Buildx alone does not provide emulation. Do not copy an
AMD64-only image to the Spark.

## 2. Configure runtime services

Create a local `.env` from the example and restrict access to it:

```sh
cp .env.example .env
chmod 600 .env
```

Edit `.env` on the DGX. Set the values supplied for the deployment; do not
commit or send this file:

```dotenv
LLM_BASE_URL=https://<llm-api-host>/v1
LLM_MODEL=<served-model-name>
LLM_API_KEY=<llm-token>

CASE_SERVICE_URL=https://<case-service-host>
CASE_SERVICE_TOKEN=<case-service-token>

EMBEDDING_BASE_URL=https://<embedding-api-host>/v1
EMBEDDING_MODEL=<served-embedding-model>
EMBEDDING_API_KEY=<embedding-token>
EMBEDDING_DIMENSIONS=<embedding-vector-size>

RAG_INDEX_BACKEND=qdrant
QDRANT_URL=http://qdrant:6333
QDRANT_API_KEY=<a-random-secret-key>
```

Replace the example placeholders with real deployment values. Do not include
angle brackets in the actual file. Generate a Qdrant key by running
`openssl rand -hex 32` on the Spark and copy its output into `.env`; do not
reuse a service password. If the deployment uses OpenRouter, use its
OpenAI-compatible base URL, the model's exact OpenRouter identifier, and the
OpenRouter key for `LLM_API_KEY`. The embedding API is configured separately:
it must provide the OpenAI-compatible `/embeddings` endpoint expected by this
project. If embeddings are hosted by another provider, use that provider's
separate base URL, model, key, and vector dimension.
The embedding client does not fall back to `OPENROUTER_API_KEY` or `LLM_API_KEY`.
Set `EMBEDDING_API_KEY` explicitly; if the same OpenRouter token is authorized
for both APIs, configure it for both settings in `.env`.

For this Docker setup, use `RAG_INDEX_BACKEND=qdrant` and
`QDRANT_URL=http://qdrant:6333`. Here `qdrant` is the Compose service name;
do not use `127.0.0.1`, which would point to the assistant container. The
Compose-managed Qdrant service is private to this stack and has no published
host port. Compose requires a Qdrant API key and configures the same key for
the Qdrant server and the assistant client. Keep it private like the other
service keys.

The chat client requires an OpenAI-compatible chat-completions endpoint with
JSON-schema response-format support. The case-service API must accept bearer
authentication and implement the paths and response shapes described in
`LATENTIA-DELIVERY-PACK.pdf`. If either endpoint uses a different contract,
configuration alone will not make it compatible.

`compose.dgx.yaml` mounts `.env` read-only as a runtime secret. It is not
copied into the image. The entrypoint reads it, copies it into the container's
temporary `/run/latentia` tmpfs so the unprivileged application can read the
embedding/indexing configuration, and then starts the application as UID
10001. Compose secrets backed by a local file are still ordinary files on the
DGX host: protect the file and use the deployment platform's secret manager
if available. The runtime config is available to the process while the
container is running; "not in the image" does not mean inaccessible to the
container or its administrator.

Set `CASE_SERVICE_URL` to the actual reachable case-service URL. Do not use
`127.0.0.1` for a service running outside this container: inside the container,
localhost refers to the assistant container itself. The same applies to
LLM or embedding services running elsewhere. Qdrant is the exception in this
setup: use the internal Compose address `http://qdrant:6333`.

## 3. Build and start

Run from the repository root, where `compose.dgx.yaml` and `.env` are located:

```sh
docker compose -f compose.dgx.yaml up --build -d
docker compose -f compose.dgx.yaml ps
docker compose -f compose.dgx.yaml logs --tail=100 assistant
```

The first build downloads Python dependencies for ARM64 and the Qdrant image;
it can take time.

Verify that the container is healthy before testing:

```sh
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/cases
```

The first request checks the assistant API. The second verifies that the
assistant can reach and authenticate with the configured case service. A
case-service failure is not an LLM or Docker build failure; inspect the
configured URL, token, network access, and container logs without printing
credentials.

The port is bound to the DGX's loopback interface by default. From another
computer, use an SSH tunnel, for example:

```sh
ssh -L 8000:127.0.0.1:8000 <user>@<dgx-host>
```

For network access without an SSH tunnel, change the Compose port mapping to
`"8000:8000"` only on a trusted network and configure the firewall/reverse
proxy appropriately. Do not expose the API publicly without TLS and suitable
access controls.

## 4. Run the delivery-pack smoke check

Use the configured app URL; the commands below use the local DGX address.

### Empty index and unsupported question

On the first run, the named `uploads` volume is empty. Check that the document
list is empty:

```sh
curl -fsS http://127.0.0.1:8000/documents
```

Ask the unsupported question in a fresh chat. The cookie jar keeps that chat's
context; the expected answer is that the assistant cannot verify the claim,
and citations should be empty:

```sh
curl -fsS -c /tmp/latentia-empty.cookies -b /tmp/latentia-empty.cookies \
  -H 'Content-Type: application/json' \
  --data '{"message":"Who is responsible for the domestic water supply in a directorate home?"}' \
  http://127.0.0.1:8000/chat
```

### Upload and query the policy PDF

Upload the original PDF from the repository. This request is synchronous and
may take time while OCR, embeddings, and indexing run:

```sh
curl -fsS \
  -F 'file=@data/latentia/documents/Public housing repairs - responsibilities - Latentia.pdf' \
  http://127.0.0.1:8000/documents
```

Verify that the response has a `document_id`, `status: "ready"`, and
`index_status: "indexed"`. If it returns an error, the document is not ready
for retrieval; inspect logs and service availability rather than treating the
upload as successful.

Ask the same question with a new cookie jar to start a fresh chat:

```sh
curl -fsS -c /tmp/latentia-policy.cookies -b /tmp/latentia-policy.cookies \
  -H 'Content-Type: application/json' \
  --data '{"message":"Who is responsible for the domestic water supply in a directorate home?"}' \
  http://127.0.0.1:8000/chat
```

Check the JSON response manually: the answer should name the Directorate, and
at least one citation should contain the uploaded response's `document_id` and
`page: 1`. The citation must refer to the ID returned by this upload, not a
previously indexed document.

## 5. Storage, reset, and scanned PDFs

The Compose volumes `uploads`, `qdrant`, and `work` persist across container
restarts:

- `uploads` holds originals, ingestion artifacts, the manifest, and extracted
  chunks.
- `qdrant` holds the vector index.
- `work` holds OCR models and temporary/cache data under `/app/work`.

Do not remove these volumes during normal restarts. A new Compose project name
creates new volumes for a clean, empty-index smoke run. Removing the `uploads`
volume deletes uploaded files and metadata; removing the `qdrant` volume
deletes indexed vectors. Back up needed data first.

Scanned PDFs require the project's RapidOCR model files. The repository's
ingestion documentation describes the `prepare-ocr` command and model
verification. From the project root, prepare the models in the running
container; their files are stored in the persistent `work` volume:

```sh
docker compose -f compose.dgx.yaml exec assistant \
  python -m final_workshop.ingest prepare-ocr
```

This needs outbound network access to the model sources. The Docker image does
not bundle OCR models. The delivery-pack smoke PDF should still be uploaded
and verified through the actual endpoint. The acceptance check for the full
original corpus additionally requires uploading/indexing all required PDFs
from an empty index; a prebuilt index alone is insufficient.

## 6. Stop and inspect

Stop the service without deleting its volumes:

```sh
docker compose -f compose.dgx.yaml down
```

Start it again with the same command in section 3 to reuse the saved index and
uploads. Check health and the documents endpoint after restart.

## 7. Updating application code and running tests

The image contains a snapshot of the application code; it does not mount the
repository's source directory. After changing application code, rebuild the
image and recreate the container. The named `uploads` and `work` volumes are
independent of the image and remain in place. The Qdrant volume is separate
and also remains in place:

```sh
docker compose -f compose.dgx.yaml up --build -d
```

Changing only `.env` does not require an image rebuild, but the container must
be restarted to read the updated runtime configuration. Changes only to tests
do not require rebuilding the application image: the runtime image does not
copy `tests/`. To run the deterministic regression subset inside a disposable
container on WSL, first build the native AMD64 image:

```sh
docker buildx build --platform linux/amd64 --load \
  -t latentia-assistant:wsl .
```

Then mount tests and fixtures read-only. Pytest is installed only in this
throwaway container; the application image is unchanged. The dummy LLM key is
for tests that initialize the app but do not make model requests:

```sh
docker run --rm --platform linux/amd64 \
  --env LLM_API_KEY=container-test-only \
  --mount type=bind,source="$PWD/tests",target=/app/tests,readonly \
  --mount type=bind,source="$PWD/StdForQuality_RAG",target=/app/StdForQuality_RAG,readonly \
  --mount type=bind,source="$PWD/.env.example",target=/app/.env.example,readonly \
  --entrypoint /bin/sh latentia-assistant:wsl \
  -c 'uv sync --frozen --no-install-project && .venv/bin/pytest -q \
    tests/clients tests/ingestion \
    tests/test_llm_intent.py tests/test_llm_evaluation.py \
    tests/test_operator_interface.py tests/test_orchestrator.py \
    tests/test_rag_integration.py \
    tests/test_cases.py::test_cases_endpoint_returns_503_when_service_unavailable'
```

This deterministic subset passed **114 tests** in the WSL AMD64 container.
It excludes live chat and case-service tests, which may call external services
or write persistent records. Run those only against isolated, resettable
services. Do not run the full suite against production or shared case data.
On DGX Spark, build and run the test container natively for ARM64 instead;
this WSL AMD64 result does not validate the ARM64 image or hardware.

To test HTTP behavior against the running application, use the checkout's
tests with `ASSISTANT_API_URL=http://127.0.0.1:8000`.

On this WSL x86-64 host, the AMD64 application image also started successfully
and `/health` returned `{"status":"ok"}`. This checks only container startup
and the local health route; it does not verify external LLM, embedding, or
case-service connectivity.

### Local WSL trial

The DGX Compose file targets ARM64. WSL on an x86-64 machine should use a
native AMD64 build instead; this checks application behavior but does not
validate ARM64 compatibility. From the repository root, stop the old container
if it is running, build the AMD64 image, then start it again:

```sh
docker stop latentia-assistant-wsl
docker buildx build --platform linux/amd64 --load -t latentia-assistant:wsl .
docker run --rm -d --name latentia-assistant-wsl \
  -p 127.0.0.1:8000:8000 \
  --mount type=bind,source="$PWD/.env",target=/run/secrets/assistant_config,readonly \
  --tmpfs /run/latentia \
  -v latentia-wsl-uploads:/data/uploads \
  -v latentia-wsl-work:/app/work \
  latentia-assistant:wsl
```

If the named container does not exist yet, skip the `docker stop` command.
Verify it with `curl -fsS http://127.0.0.1:8000/health`. The WSL volumes
preserve uploads and the index between container recreations. If the case
service is also running locally, make sure its URL in `.env` is reachable
from inside Docker; container `127.0.0.1` refers to the container itself.

## Known limitations before production

- ARM64 dependency installation and performance must be verified on the actual
  DGX Spark; this setup has not been validated on that hardware.
- The current health endpoint checks that the assistant process responds; it
  does not prove that the LLM, embedding provider, or case service is healthy.
- OCR runs on CPU. The container does not install a local GPU LLM or configure
  NVIDIA GPU access.
- Conversation state is held in the assistant process. A container restart
  loses active chats; multiple replicas do not share chat state.
- The local case service is a development dummy with in-memory records. Use
  the supplied hosted case-service URL and token for deployment.
- Configure TLS, firewall policy, resource limits, backups, log retention, and
  monitoring before exposing the service beyond a controlled smoke test.
