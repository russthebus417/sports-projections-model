"""Authenticated snapshot ingestion and public, read-only SSE delivery.

This gateway does not run or replace the sports model. A trusted model process
publishes the original dashboard JSON after a successful, complete export.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

MAX_BYTES = 8 * 1024 * 1024
DEFAULT_ORIGIN = "https://russthebus417.github.io"
HEARTBEAT_SECONDS = 15


def encode(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=True, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class Snapshot:
    generation: datetime
    revision: str
    body: bytes


def validate(data: Any) -> Snapshot:
    if not isinstance(data, dict) or not isinstance(data.get("meta"), dict):
        raise ValueError("missing snapshot metadata")
    if not isinstance(data.get("slate"), list) or not isinstance(data.get("consolidated_discrepancies"), list):
        raise ValueError("missing slate or signals list")
    meta = data["meta"]
    if not isinstance(meta.get("schema_version"), str) or not meta["schema_version"]:
        raise ValueError("missing schema version")
    try:
        generated = datetime.fromisoformat(str(meta["generated_at_et"]).replace("Z", "+00:00"))
        if generated.utcoffset() is None:
            raise ValueError()
        generated = generated.astimezone(timezone.utc)
    except (ValueError, TypeError, KeyError):
        raise ValueError("invalid or timezone-less generation timestamp") from None
    if (generated - datetime.now(timezone.utc)).total_seconds() > 300:
        raise ValueError("generation timestamp is in the future")
    keys = set()
    for game in data["slate"]:
        if not isinstance(game, dict) or not game.get("sport") or not game.get("event_id"):
            raise ValueError("game missing sport or event id")
        if not isinstance(game.get("away"), dict) or not isinstance(game.get("home"), dict):
            raise ValueError("game missing team data")
        if not isinstance(game.get("markets", []), list) or not isinstance(game.get("proj", {}), dict):
            raise ValueError("invalid game markets or projection")
        key = (str(game["sport"]), str(game["event_id"]))
        if key in keys:
            raise ValueError("duplicate sport/event id")
        keys.add(key)
    for sig in data["consolidated_discrepancies"]:
        if not isinstance(sig, dict) or (str(sig.get("sport")), str(sig.get("event_id"))) not in keys:
            raise ValueError("signal has no matching slate game")
    body = encode(data)
    if len(body) > MAX_BYTES:
        raise ValueError("snapshot too large")
    return Snapshot(generated, hashlib.sha256(body).hexdigest(), body)


class SnapshotStore:
    def __init__(self, file: Path | None):
        self.file = file
        self.condition = asyncio.Condition()
        self.latest: Snapshot | None = None
        if file and file.is_file():
            # A damaged disk snapshot should fail visibly rather than be called current.
            if file.stat().st_size > MAX_BYTES:
                raise ValueError("stored snapshot too large")
            self.latest = validate(json.loads(file.read_bytes()))

    def _save(self, snapshot: Snapshot) -> None:
        if self.file is None:
            return
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(self.file.suffix + ".tmp")
        with tmp.open("wb") as f:
            f.write(snapshot.body)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.file)

    async def publish(self, data: Any) -> tuple[Snapshot, bool]:
        current = validate(data)
        async with self.condition:
            if self.latest:
                if current.generation < self.latest.generation:
                    raise ValueError("snapshot is older than the active snapshot")
                if current.revision == self.latest.revision:
                    return self.latest, False
                if current.generation == self.latest.generation:
                    raise ValueError("changed snapshot has the same generation timestamp")
            await asyncio.to_thread(self._save, current)
            self.latest = current
            self.condition.notify_all()
        return current, True

    async def updates(self):
        """Latest-only delivery; a slow viewer never queues unlimited snapshots."""
        revision = None
        while True:
            async with self.condition:
                try:
                    await asyncio.wait_for(
                        self.condition.wait_for(lambda: self.latest is not None and self.latest.revision != revision),
                        timeout=HEARTBEAT_SECONDS,
                    )
                except asyncio.TimeoutError:
                    item = None
                else:
                    item = self.latest
            if item is None:
                yield b"event: heartbeat\ndata: {}\n\n"
            else:
                revision = item.revision
                # JSON is single-line; SSE cannot be injected through JSON string fields.
                yield f"id: {revision}\nevent: snapshot\ndata: ".encode() + item.body + b"\n\n"


def create_app(publish_token: str | None = None, state_file: Path | None = None,
               origins: list[str] | None = None) -> FastAPI:
    token = publish_token if publish_token is not None else os.environ.get("PUBLISH_TOKEN", "")
    if state_file is None and os.environ.get("LIVE_STATE_FILE"):
        state_file = Path(os.environ["LIVE_STATE_FILE"])
    if origins is None:
        origins = [s.strip() for s in os.environ.get("ALLOWED_ORIGINS", DEFAULT_ORIGIN).split(",") if s.strip()]

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.snapshots = SnapshotStore(state_file)
        yield

    app = FastAPI(title="Sports Projections live transport", lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=origins,
                       allow_methods=["GET"], allow_headers=[], allow_credentials=False)

    @app.get("/health")
    async def health(request: Request):
        store = request.app.state.snapshots
        last = store.latest
        age = (datetime.now(timezone.utc) - last.generation).total_seconds() if last else None
        return {"status": "ready" if last else "awaiting_model",
                "snapshot_age_seconds": round(max(0, age)) if age is not None else None}

    @app.get("/api/snapshot")
    async def snapshot(request: Request):
        last = request.app.state.snapshots.latest
        if last is None:
            raise HTTPException(503, "Awaiting model snapshot")
        return JSONResponse(json.loads(last.body), headers={"Cache-Control": "no-store"})

    @app.get("/api/events")
    async def events(request: Request):
        return StreamingResponse(request.app.state.snapshots.updates(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache, no-transform",
                                          "X-Accel-Buffering": "no"})

    @app.post("/api/publish")
    async def publish(request: Request):
        # No token means no publishing; never accept an unauthenticated writer.
        if not token:
            raise HTTPException(503, "Writer has not been configured")
        if not hmac.compare_digest(request.headers.get("authorization", "").encode(),
                                   ("Bearer " + token).encode()):
            raise HTTPException(401, "Unauthorized")
        raw = bytearray()
        async for part in request.stream():
            if len(raw) + len(part) > MAX_BYTES:
                raise HTTPException(413, "Snapshot too large")
            raw.extend(part)
        try:
            payload = json.loads(raw)
            item, changed = await request.app.state.snapshots.publish(payload)
        except (ValueError, UnicodeError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from None
        return {"accepted": True, "changed": changed, "revision": item.revision}

    return app


app = create_app()
