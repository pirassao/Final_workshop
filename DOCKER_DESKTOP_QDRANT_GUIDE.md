# Docker Desktop: Qdrant and Running the App

## 1. Does the app use a remote Qdrant server?

The single-container Docker Desktop steps below use `RAG_INDEX_BACKEND=local`.
The app saves vectors in a SQLite file inside its `uploads` Docker volume.
They do not start a Qdrant service.

For the DGX Spark deployment, `compose.dgx.yaml` starts Qdrant in a second
container. The assistant connects to it with `QDRANT_URL=http://qdrant:6333`.
Use that Compose setup when you want Qdrant; setting `RAG_INDEX_BACKEND=qdrant`
in the single-container command below is not enough.

```mermaid
flowchart LR
    A[Single assistant container] --> B[SQLite vectors in persistent volume]
    C[DGX Compose assistant] --> D[Qdrant service container]
    D --> E[Persistent Qdrant volume]
```

## 2. Run the app with Docker Desktop

These single-container steps are for Docker Desktop on a normal Windows or Mac
computer. They use the local SQLite index. Keep Docker Desktop open. Open
PowerShell (Windows) or a terminal, and go to the project folder. For the
two-container Qdrant deployment, use [DGX_SPARK_DOCKER.md](./DGX_SPARK_DOCKER.md)
on the Spark.

### Step 1: Make your private settings file

Copy the example file:

```powershell
Copy-Item .env.example .env
```

Open `.env` in VS Code. Fill in the real service details and keys given to you:

- `LLM_BASE_URL`, `LLM_MODEL`, and `LLM_API_KEY`
- `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_API_KEY`, and
  `EMBEDDING_DIMENSIONS`
- `CASE_SERVICE_URL` and `CASE_SERVICE_TOKEN`
- Set `RAG_INDEX_BACKEND=local`

Save `.env`. Do not send it to anyone or commit it to Git. The app needs
`EMBEDDING_API_KEY` separately; it does not automatically reuse the LLM key.

If a case service is running on your own computer, set its URL to
`http://host.docker.internal:8001`, not `http://127.0.0.1:8001`.
Inside Docker, `127.0.0.1` points to the app container, not your computer.
For a service hosted elsewhere, use its supplied reachable URL.

### Step 2: Build the app image

Run this in the project folder:

```powershell
docker buildx build --platform linux/amd64 --load -t latentia-assistant:desktop .
```

This makes the app image. `.env` is excluded from the build, so the keys are
not copied into the image.

### Step 3: Start the container

Run this PowerShell command from the same project folder:

```powershell
docker run -d --name latentia-assistant-desktop `
  -p 127.0.0.1:8000:8000 `
  --mount "type=bind,source=$((Resolve-Path .env).Path),target=/run/secrets/assistant_config,readonly" `
  --tmpfs /run/latentia `
  -v latentia-desktop-uploads:/data/uploads `
  -v latentia-desktop-work:/app/work `
  latentia-assistant:desktop
```

The `.env` file stays on your computer and is mounted read-only while the
container runs. The entrypoint copies settings to temporary memory so the app
can read them, then starts the app as a non-root user. This keeps `.env` out
of the image, but a Docker administrator can still access running container
settings. Protect your computer and Docker Desktop account.

The two named Docker volumes keep uploaded files and the index when the
container is stopped or replaced. Do not remove them unless you want to delete
that data.

### Step 4: Check the app

Open these addresses in a browser:

- App: <http://127.0.0.1:8000>
- Health check: <http://127.0.0.1:8000/health>

The health check should show `{"status":"ok"}`. This checks the app only; it
does not check the LLM, embedding, or case service. To check the case service,
open <http://127.0.0.1:8000/cases>. If it fails, check the service URL, token,
and network access. Do not paste keys into logs or messages.

### Step 5: Stop or restart

Stop the app:

```powershell
docker stop latentia-assistant-desktop
```

Start it again:

```powershell
docker start latentia-assistant-desktop
```

To see startup messages:

```powershell
docker logs --tail 100 latentia-assistant-desktop
```

To remove only the container (the named data volumes remain):

```powershell
docker rm -f latentia-assistant-desktop
```

This Desktop setup builds an **AMD64** image. It is not proof that the app
works on DGX Spark ARM64; build and test on the Spark to verify that platform.
