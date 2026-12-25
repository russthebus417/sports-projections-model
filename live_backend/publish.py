"""Send a completed dashboard.json to the configured live gateway.

CLI: python -m live_backend.publish output/dashboard/dashboard.json
LIVE_BASE_URL and PUBLISH_TOKEN are environment variables, never browser data.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

from .server import MAX_BYTES, validate


class NoRedirect(HTTPRedirectHandler):
    # Do not forward a writer credential to a redirected host.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def publish_file(path: Path) -> dict:
    url = os.environ.get("LIVE_BASE_URL", "").rstrip("/")
    token = os.environ.get("PUBLISH_TOKEN", "")
    origin = urlsplit(url)
    if not url or not token:
        raise RuntimeError("Configure LIVE_BASE_URL and PUBLISH_TOKEN in the model environment")
    if not origin.hostname or origin.username or origin.password or origin.query or origin.fragment:
        raise RuntimeError("Invalid gateway URL")
    if origin.scheme != "https" and not (origin.scheme == "http" and origin.hostname in {"localhost", "127.0.0.1"}):
        raise RuntimeError("Use an HTTPS gateway URL")
    if path.stat().st_size > MAX_BYTES:
        raise ValueError("Snapshot too large")
    snapshot = validate(json.loads(path.read_bytes()))
    req = Request(url + "/api/publish", data=snapshot.body, method="POST",
                  headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    with build_opener(NoRedirect()).open(req, timeout=45) as response:
        return json.load(response)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    print(json.dumps(publish_file(args.snapshot)))
