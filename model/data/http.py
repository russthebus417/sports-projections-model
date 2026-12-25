"""Small HTTP helper: retries, timeouts, optional on-disk cache."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import requests

import config

_session = requests.Session()
_session.headers.update({"User-Agent": config.USER_AGENT, "Accept": "application/json, text/csv, */*"})


class FetchError(RuntimeError):
    pass


def _cache_path(url: str) -> Path:
    return config.CACHE_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".cache")


def get(url: str, *, params: dict | None = None, headers: dict | None = None,
        timeout: float | None = None, cache_seconds: float = 0, as_json: bool = True,
        stale_seconds: float = 0) -> Any:
    """GET with retries. Returns parsed JSON (default) or raw bytes.

    stale_seconds: if every try fails, accept a saved copy up to this old. Only for slow-moving season
    totals, never for odds, injuries or scores.
    """
    full = requests.Request("GET", url, params=params).prepare().url or url
    cp = _cache_path(full)
    if cache_seconds and cp.exists() and time.time() - cp.stat().st_mtime < cache_seconds:
        raw = cp.read_bytes()
        return json.loads(raw) if as_json else raw
    last: Exception | None = None
    for attempt in range(config.HTTP_RETRIES):
        try:
            r = _session.get(url, params=params, headers=headers, timeout=timeout or config.HTTP_TIMEOUT)
            if r.status_code in (429, 500, 502, 503, 504):
                raise FetchError(f"HTTP {r.status_code} for {full}")
            r.raise_for_status()
            body = r.json() if as_json else r.content   # parse first, so a broken reply is never saved
            if cache_seconds:
                config.CACHE_DIR.mkdir(parents=True, exist_ok=True)
                cp.write_bytes(r.content)
            return body
        except (requests.RequestException, FetchError, ValueError) as e:
            last = e
            time.sleep(1.5 * (attempt + 1))
    if stale_seconds and cp.exists() and time.time() - cp.stat().st_mtime < stale_seconds:
        hours = (time.time() - cp.stat().st_mtime) / 3600
        print(f"WARNING: {url} is down; using a saved copy from {hours:.1f} hours ago")
        raw = cp.read_bytes()
        return json.loads(raw) if as_json else raw
    raise FetchError(f"Failed to fetch {full}: {last!r}")


def probe(url: str, timeout: float = 25) -> dict:
    """One-shot status probe used by the feed audit."""
    t = time.time()
    try:
        r = _session.get(url, timeout=timeout)
        return {"status": r.status_code, "bytes": len(r.content), "secs": round(time.time() - t, 2),
                "ok": r.ok}
    except requests.RequestException as e:
        return {"status": None, "error": type(e).__name__, "secs": round(time.time() - t, 2), "ok": False}
