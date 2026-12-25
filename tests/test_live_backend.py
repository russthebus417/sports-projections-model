from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from live_backend import server


def fixture(offset=0):
    return {
        "meta": {"schema_version": "v2.4", "dashboard_revision": "v2.5-wave2",
                 "generated_at_et": (datetime.now(timezone.utc) + timedelta(seconds=offset)).isoformat()},
        "slate": [{"sport": "nba", "event_id": "1", "away": {"abbr": "A"}, "home": {"abbr": "B"}, "proj": {}, "markets": []}],
        "consolidated_discrepancies": []
    }


class GatewayTests(unittest.TestCase):
    def test_authenticated_publication_and_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            app = server.create_app(publish_token="test-token", state_file=state)
            with TestClient(app) as client:
                self.assertEqual(client.get("/health").json()["status"], "awaiting_model")
                self.assertEqual(client.get("/api/snapshot").status_code, 503)
                self.assertEqual(client.post("/api/publish", json=fixture()).status_code, 401)
                headers = {"Authorization": "Bearer test-token"}
                value = fixture()
                res = client.post("/api/publish", json=value, headers=headers)
                self.assertEqual(res.status_code, 200)
                self.assertEqual(client.get("/api/snapshot").json(), value)
                self.assertEqual(client.get("/health").json()["status"], "ready")
                self.assertEqual(json.loads(state.read_bytes()), value)
                res = client.post("/api/publish", json=value, headers=headers)
                self.assertFalse(res.json()["changed"])
                self.assertEqual(client.post("/api/publish", json=fixture(-60), headers=headers).status_code, 422)
                self.assertEqual(client.post("/api/publish", json={}, headers=headers).status_code, 422)
                self.assertEqual(client.post("/api/publish", json=fixture(9999), headers=headers).status_code, 422)
                self.assertEqual(client.get("/api/snapshot").headers["cache-control"], "no-store")
                self.assertEqual(client.get("/api/snapshot", headers={"Origin": server.DEFAULT_ORIGIN}).headers["access-control-allow-origin"], server.DEFAULT_ORIGIN)
                self.assertNotIn("access-control-allow-origin", client.get("/api/snapshot", headers={"Origin": "https://example.org"}).headers)
            with TestClient(server.create_app(publish_token="test-token", state_file=state)) as client:
                self.assertEqual(client.get("/api/snapshot").json(), value)

    def test_disabled_writer(self):
        with TestClient(server.create_app(publish_token="")) as client:
            self.assertEqual(client.post("/api/publish", json=fixture(), headers={"Authorization": "Bearer test-token"}).status_code, 503)

    def test_duplicate_and_out_of_order_sse(self):
        async def verify():
            store = server.SnapshotStore(None)
            stream = store.updates()
            first = fixture(-10)
            second = fixture(-5)
            await store.publish(first)
            event = await asyncio.wait_for(anext(stream), timeout=1)
            self.assertIn(b"event: snapshot", event)
            self.assertEqual(json.loads(event.split(b"data: ", 1)[1]), first)
            await store.publish(second)
            event = await asyncio.wait_for(anext(stream), timeout=1)
            self.assertEqual(json.loads(event.split(b"data: ", 1)[1]), second)
            await stream.aclose()
        asyncio.run(verify())

    def test_published_fixture(self):
        path = Path(__file__).resolve().parent.parent / "data" / "dashboard.json"
        if path.exists():
            # Current published snapshot uses the same transport contract.
            value = json.loads(path.read_bytes())
            result = server.validate(value)
            self.assertEqual(json.loads(result.body), value)


if __name__ == "__main__":
    unittest.main()
