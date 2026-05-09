"""
Iteration 7 regression tests:
  (1) GET /api/channels still returns 8 default channels (regression).
  (2) PUT /api/channels/{id} renames a channel (owner has implicit MANAGE_CHANNELS).
  (3) Renamed channel persists (GET /api/channels reflects new name).
  (4) PUT /api/channels/{invalid_id} returns 400 / 404.
"""
import os
import uuid
import pytest
import requests


def _read_frontend_env():
    p = "/app/frontend/.env"
    if os.path.isfile(p):
        for line in open(p):
            if line.startswith("REACT_APP_BACKEND_URL="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or _read_frontend_env() or "").rstrip("/")
assert BASE_URL
OWNER = ("owner", "owner123")


@pytest.fixture(scope="module")
def owner():
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": OWNER[0], "password": OWNER[1]})
    assert r.status_code == 200, r.text
    body = r.json()
    return {"token": body["access_token"], "headers": {"Authorization": f"Bearer {body['access_token']}"}}


class TestChannelsList:
    def test_get_channels_returns_8(self, owner):
        r = requests.get(f"{BASE_URL}/api/channels", headers=owner["headers"])
        assert r.status_code == 200, r.text
        chans = r.json()
        assert isinstance(chans, list)
        assert len(chans) == 8, f"expected 8 default channels, got {len(chans)}"
        keys = sorted(c["key"] for c in chans)
        assert keys == sorted([
            "schedule", "archive", "inventory_main", "inventory_alt",
            "chat", "notifications", "members", "roles",
        ])
        for c in chans:
            assert "_id" not in c, f"raw _id leaks: {c}"
            assert isinstance(c["id"], str) and len(c["id"]) > 0


class TestChannelRename:
    def test_rename_inventory_alt_channel_and_revert(self, owner):
        # find inventory_alt
        r = requests.get(f"{BASE_URL}/api/channels", headers=owner["headers"])
        assert r.status_code == 200
        target = next((c for c in r.json() if c["key"] == "inventory_alt"), None)
        assert target, "inventory_alt channel not found"
        original = target["name"]
        new_name = f"AltStore_{uuid.uuid4().hex[:6]}"

        try:
            # PUT new name
            put = requests.put(
                f"{BASE_URL}/api/channels/{target['id']}",
                headers=owner["headers"],
                json={"name": new_name},
            )
            assert put.status_code == 200, f"PUT failed: {put.status_code} {put.text[:300]}"
            data = put.json()
            assert data["name"] == new_name
            assert data["id"] == target["id"]
            assert data["key"] == "inventory_alt"

            # GET to verify persistence
            r2 = requests.get(f"{BASE_URL}/api/channels", headers=owner["headers"])
            assert r2.status_code == 200
            fresh = next(c for c in r2.json() if c["id"] == target["id"])
            assert fresh["name"] == new_name, f"rename not persisted: {fresh['name']!r}"
        finally:
            # revert
            requests.put(
                f"{BASE_URL}/api/channels/{target['id']}",
                headers=owner["headers"],
                json={"name": original},
            )

    def test_rename_invalid_id_returns_4xx(self, owner):
        # Garbage id (not a valid ObjectId)
        r = requests.put(
            f"{BASE_URL}/api/channels/not-a-real-id",
            headers=owner["headers"],
            json={"name": "Whatever"},
        )
        assert r.status_code in (400, 404, 422), f"expected 400/404/422, got {r.status_code}"

    def test_rename_nonexistent_objectid_returns_404(self, owner):
        # Valid ObjectId format but does not exist
        r = requests.put(
            f"{BASE_URL}/api/channels/507f1f77bcf86cd799439011",
            headers=owner["headers"],
            json={"name": "Whatever"},
        )
        assert r.status_code == 404, f"expected 404, got {r.status_code}: {r.text[:200]}"

    def test_rename_empty_name_rejected(self, owner):
        # validation: name must be non-empty
        r = requests.get(f"{BASE_URL}/api/channels", headers=owner["headers"])
        target = next(c for c in r.json() if c["key"] == "inventory_alt")
        bad = requests.put(
            f"{BASE_URL}/api/channels/{target['id']}",
            headers=owner["headers"],
            json={"name": ""},
        )
        assert bad.status_code in (400, 422), f"empty name should be rejected, got {bad.status_code}"
