# Live sports projection transport

## What is implemented

The gateway is a small Python web service with an authenticated writer and a public, read-only event stream. It delivers the original dashboard JSON immediately on accepted publication, not by browser polling. It is **not** a replacement projection engine and does not compute EV, projected scores, injury adjustments, or live in-game estimates.

- `GET /health` — service status and age of the active model snapshot.
- `GET /api/snapshot` — latest accepted raw dashboard JSON, or HTTP 503 if the model hasn't published.
- `GET /api/events` — Server-Sent Events (SSE), initial snapshot, new snapshots, and heartbeat messages.
- `POST /api/publish` — validated, authenticated snapshot publication (server-side producer only).

The stream sends only the latest snapshot and rejects out-of-order and ambiguous same-generation changes. A persistent file can restore the most recent accepted snapshot at restart; consumers see its original generation timestamp. The frontend distinguishes connected live data from the published GitHub fallback and flags aging data.

## Run locally

From the repository root, install the service requirements, configure a locally generated writer token (never commit this value), and run:

```sh
python -m pip install -r live_backend/requirements.txt
python -m uvicorn live_backend.server:app --host 127.0.0.1 --port 8000 --workers 1
```

Set environment variables with your local shell or hosting secret manager:
- `PUBLISH_TOKEN`: high-entropy secret shared only by the trusted publisher and gateway.
- `LIVE_BASE_URL`: publisher's HTTPS gateway URL, e.g. a host-assigned URL (http://127.0.0.1:8000 is allowed for development).
- `LIVE_STATE_FILE`: optional path on persistent storage; use a mounted volume when deployed.
- `ALLOWED_ORIGINS`: comma-separated exact web origins. Defaults to this project's GitHub Pages origin.

After a complete model export, run:

```sh
python -m live_backend.publish output/dashboard/dashboard.json
```

The publisher checks the timestamp and contract as well as the server. Do not publish secret credentials or provider internals; publish only the public dashboard output.

## Deploy the service

The Dockerfile builds a portable, single-instance gateway from the repository root:

```sh
docker build -f live_backend/Dockerfile -t sports-projections-live .
```

Deploy using an always-on host supporting Python containers, HTTPS streaming, and durable storage. The optional `render.example.yaml` is an illustrative free-service gateway blueprint, not an active deployment. Free instances can sleep and have no persistent disk. The GitHub data branch remains the recovery source. Do not upgrade, attach a paid disk, or add a paid API key without the owner's explicit approval. For horizontally scaled instances, replace the in-process notification/state store with a shared database and pub/sub system.

Once the service is reachable, **only** set `data/live-config.json`'s `base_url` to the public HTTPS service URL after confirming real model snapshots arrive. Leave it null until then. Never add the token or odds API key to any website file. To roll back to static mode, set the URL to null. If connectivity drops, the existing GitHub snapshot remains available and cannot overwrite a newer received live snapshot.

## Connecting the projection engine (pending latest complete source)

The existing GitHub project is the presentation layer. The latest V2.5 source is now in the sibling `model/` directory. The ZIP did not include the historical SQLite database or V2.3 report. No missing historical figures are reconstructed.

The present scheduled workflow runs the supplied code with no paid API key. For a future more responsive event-driven runner:
1. Reproduce its current output and verify its test suite.
2. Put the engine in a private source repository or private build context if its internals should not be publicly visible. Keep provider keys/credentials in the host secret manager.
3. Identify each provider's authorized data feeds, change notifications, request budget, and latency.
4. Add a producer that runs the model when relevant inputs change, reuses probability distributions for quote-only changes where valid, and calls publish only after a validated export. For a polling-only provider, poll server-side within its rate limits; never claim that this upstream source is streaming.
5. Persist model database, historical prediction/closing snapshots, outcomes, and data caches. Prevent overlapping model runs and preserve pregame prediction history.
6. Measure actual service resource needs and estimate compute and provider costs before deployment. Activate the website only after testing end-to-end.

In-game projections are a separate sport-specific feature, not implied by live pregame publication.

## Tests

```sh
python -m pip install -r live_backend/requirements.txt httpx
python -m unittest discover -s tests -p 'test_live_backend.py'
node tests/live-client.test.js
node tests/companion.test.js
```
