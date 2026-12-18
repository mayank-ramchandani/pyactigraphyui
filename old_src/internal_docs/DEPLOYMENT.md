# Deployment and operations

## Build identity

Set:

```text
APP_VERSION=<release-or-image-tag>
GIT_COMMIT=<commit-sha>
VITE_APP_VERSION=<frontend-release>
```

Confirm the deployed backend using `GET /api/version` after every release.
For this revision, confirm:

```json
"missingness_nonwear_valid_day_qc": true,
"background_light_preview_jobs": true,
"gt3x_light_content_detection": true,
"gt3x_streaming_lux_extraction": true,
"background_light_analysis_jobs": true,
"consumer_wearable_import": true,
"consumer_wearable_import_preflight": true
```

## Python 3.9 startup compatibility

The production Dockerfile uses `python:3.9-slim`. Use
`typing.Optional[T]` or `typing.Union[A, B]` for backend type annotations,
including FastAPI route parameters. Python 3.10-style `T | None` annotations
can raise TypeError at module import or when the framework resolves types.
Adding postponed annotations alone does not guarantee FastAPI compatibility.

Before deploying, build the existing Dockerfile and verify that its actual
Python runtime can import the complete ASGI app and register the consumer
routes (run from the Git repository root):

```powershell
docker build -t actilab:startup-check .
docker run --rm --entrypoint python actilab:startup-check -c "from src.backend.app import app; p=app.openapi()['paths']; assert 'post' in p['/api/jobs/consumer-wearable/convert']; assert 'get' in p['/api/jobs/consumer-wearable/convert']; print('Backend import and route registration passed')"
```

A successful Docker image build does not guarantee that the server will
start. Run the startup check before pushing the image to production, and
then confirm the active revision via the read-only availability endpoint.
The unit test `backend.tests.test_python39_compatibility` additionally
checks Python 3.9 grammar and rejects incompatible union annotations in
production backend modules. This static check is not a replacement for
running the production image.

## Garmin / Fitbit upload deployment verification

Deploy the matching frontend **and** backend source. In particular, the backend
image must include `src/backend/consumer_wearable_import.py` and
`src/backend/consumer_wearable_converter.py`, and the running ASGI application
must register the consumer router through `src/backend/app.py`. Deploy a new
Azure Container Apps revision using the updated image; ensure traffic is routed
to the expected revision. A frontend-only deployment cannot provide the new API.

Check the **actual backend URL configured in VITE_API_BASE_URL**, not the
frontend URL. The following checks are read-only and do not upload health data:

```powershell
$backend = "https://YOUR-ACTUAL-BACKEND-HOST"
Invoke-RestMethod "$backend/api/version"
Invoke-RestMethod "$backend/api/jobs/consumer-wearable/convert"
```

The second call must return HTTP 200 and JSON with
`consumer_wearable_import: true`, `converter_version`, and `max_upload_bytes`.
If OpenAPI is enabled, `/openapi.json` should list GET and POST on the exact
`/api/jobs/consumer-wearable/convert` path. An HTTP 404 means the route is
absent or not forwarded, not an invalid archive; HTTP 405 indicates that the
preflight GET is not supported (for example, an older POST-only release).
An HTML 200 generally indicates a frontend fallback or incorrect API base.
Check the active Azure revisions, image tag/commit, ingress routing, and the
configured frontend API base URL. If needed, rebuild the backend image before
deploying it; simply restarting the old image cannot add the route.

After the availability check succeeds, test the upload/status/download chain
using a small synthetic archive, not participant data:

```powershell
python src/validation/check_consumer_import_deployment.py --backend-url "$backend" --synthetic-upload
```

The command uses the exact configured backend URL and preserves session cookies
during polling and artifact retrieval. Without `--synthetic-upload` it only
checks availability and server version. A job-status or artifact 404 after
successful upload can indicate revision/replica mismatch or inaccessible job
storage; use consistent active revisions, session affinity and persistent
shared APP_DATA_DIR as appropriate.

## Frontend environment

```text
VITE_API_BASE_URL=https://your-backend.example/
VITE_GITHUB_REPOSITORY_URL=https://github.com/owner/repository
VITE_GITHUB_DOCS_URL=https://github.com/owner/repository/tree/main/src/docs
VITE_ENABLE_AUTH_RUNS=false
```

The Documentation page always displays a clickable GitHub docs link. Set `VITE_GITHUB_DOCS_URL` to the exact deployed branch/path. When it is omitted, the frontend derives `/tree/main/src/docs` from `VITE_GITHUB_REPOSITORY_URL`, then uses the bundled project repository as a final fallback. Verify the link after each deployment.

## CORS

Add frontend origins through:

```text
CORS_ALLOW_ORIGINS=https://frontend-one.example,https://frontend-two.example
```

Do not solve a CORS problem by allowing untrusted origins in production.

## Persistent application data

Set `APP_DATA_DIR` to a mounted persistent path when feedback, diagnostics, and progress state must survive container revisions:

```text
APP_DATA_DIR=/data/actigraphy-ui
```

Feedback is stored in `${APP_DATA_DIR}/feedback.jsonl`. The application enforces a 30-day retention period for each feedback submission, required contact email, and attached technical context. Cleanup runs at backend startup, every 24 hours, and whenever feedback is submitted, listed, or exported.

Without persistent storage, `/tmp` data is ephemeral.

## Large uploads

Every layer must accept the intended file size:

- browser/frontend hosting path;
- Nginx or ingress;
- Azure Container Apps configuration;
- any upstream gateway;
- application server and timeout;
- temporary storage.

An HTTP 413 generated by Nginx is not fixed by changing FastAPI alone.

## Memory and concurrency

A raw file can expand substantially during decoding. Prefer streamed processing, avoid loading high-frequency XYZ into a complete Pandas DataFrame, and account for concurrent users.

Review:

- container memory limit;
- worker count;
- Java heap when converter paths are used;
- raw chunk/page size;
- temporary output size;
- simultaneous analyses.

GT3X streaming controls:

```text
GT3X_STREAM_CHUNK_SECONDS=300
GT3X_PROGRESS_EVENT_INTERVAL=100000
GT3X_DEDUPE_WINDOW_SECONDS=300
GT3X_ISM_FILL_CHUNK_SECONDS=300
GT3X_LIGHT_EPOCH_PERIOD=30
```

The defaults keep raw GT3X buffers small. Increasing the chunk duration can
improve throughput slightly but also increases peak memory. Multiple workers or
simultaneous large requests multiply the per-request memory requirement.

Large-file activity preview, light preview, light-channel discovery,
multichannel light preview, batch light analysis, and activity/sleep analysis
use the bounded background executor.
Keep the worker count at one on a 2 GiB deployment:

```text
ANALYSIS_JOB_MAX_WORKERS=1
ANALYSIS_JOB_TTL_SECONDS=21600
```

Per-job input files are deleted after completion; job metadata and result JSON
are retained until the TTL. The original synchronous endpoints remain for API
compatibility, but the bundled frontend uses `/api/jobs/preview/basic` and
`/api/jobs/analyze/basic`. It also uses `/api/jobs/light/preview`,
`/api/jobs/light/rgb-preview`, `/api/jobs/light/channels`, and
`/api/jobs/light/analyze` for light data.

## Request duration

Azure Container Apps HTTP ingress has a fixed 240-second request timeout.
Streaming fixes raw-decoding memory amplification; background jobs ensure raw
activity/light preview, activity/sleep analysis, and batch light-metric
execution no longer count against that HTTP deadline. The
initial browser upload still does. If the upload itself approaches 240 seconds,
use direct/resumable Azure Blob upload rather than sending file bytes through
the Container Apps HTTP endpoint.

The bundled queue runs inside the API container. Configure the Container App
with **minimum replicas = 1** so Azure cannot scale it to zero while a detached
job is running. For the simplest local-job deployment, also use **maximum
replicas = 1**. A production multi-replica deployment should use shared
`APP_DATA_DIR` plus a durable external queue, or an Azure Container Apps Job.

Use **single revision mode** and route 100% of traffic to the current revision.
If more than one replica is required, enable HTTP session affinity and mount an
Azure Files share at `/data/actigraphy-ui`; setting `APP_DATA_DIR` alone does
not create persistent storage. The bundled frontend includes credentials on
job requests so Azure's affinity cookie can be used.

## Progress polling with replicas

Progress and job records are mirrored to `APP_DATA_DIR`. For multiple replicas,
use shared storage. In-memory job execution is not restart-resilient; use a
durable queue/Container Apps Job when automatic recovery is required.

## Diagnostic settings

```text
DIAGNOSTIC_LOG_MAX_MB=50
DIAGNOSTIC_SHA256_MAX_MB=512
DIAGNOSTIC_TRACEBACK_CHARS=12000
DIAGNOSTIC_SUPPRESSED_ERROR_LIMIT=30
GENEACTIV_DIAGNOSTIC_PAGE_INTERVAL=5000
GT3X_PROGRESS_EVENT_INTERVAL=100000
ANALYSIS_PROGRESS_TTL_SECONDS=21600
ANALYSIS_JOB_MAX_WORKERS=1
ANALYSIS_JOB_TTL_SECONDS=21600
EXPOSE_SERVER_ERROR_DETAILS=false
```

Expose detailed server errors only during controlled debugging.

## Release procedure

1. Merge and tag the intended commit.
2. Build frontend and backend from the same commit.
3. Deploy the backend image.
4. Confirm `/api/version` and feature flags.
5. Deploy the frontend with the correct backend URL.
6. Run a small representative recording and review its preprocessing/diagnostic summary.
7. Confirm the daily QC table on a gapped/non-wear test file.
8. Confirm a GT3X fixture with type-`0x05` records returns `LIGHT` and `LIGHT_LUX`.
9. Confirm a no-light GT3X returns `light_detection.status = not_present` without an error.
10. Run a large GENEActiv light preview and confirm job polling completes.
11. Run a selected multi-metric light analysis and confirm the file is loaded once.
12. Run a large-file activity diagnostic test.
13. Download and inspect diagnostics.
14. Update `docs/CHANGELOG.md`.


### Feedback notification email

To email a minimal notification when feedback is submitted, configure `FEEDBACK_NOTIFICATION_TO` (defaults to `mramchandani@stjoes.ca`), `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, `SMTP_USE_TLS`, and SMTP credentials where required. Store `SMTP_PASSWORD` as an Azure secret rather than in source control. Notification delivery is best-effort: feedback is persisted even if email delivery fails.
