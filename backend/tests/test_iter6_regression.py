"""
Iteration 6 regression tests — focused on two bug-fixes from iter5:
  (1) /api/schedule/archive (legacy) must return 404 (NOT 500); canonical is /api/schedule/archive/snapshots
  (2) PUT /api/auth/me 5x sequential — no E11000 / 500
  (3) POST /api/members no longer triggers email dup-key
  (4) GET /api/auth/me does NOT include legacy 'email' field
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
    return {"token": body["access_token"], "user": body["user"],
            "headers": {"Authorization": f"Bearer {body['access_token']}"}}


# ---------- (1) Legacy archive endpoint must 404 (not 500) ----------
class TestLegacyArchive404:
    def test_legacy_schedule_archive_404(self, owner):
        r = requests.get(f"{BASE_URL}/api/schedule/archive", headers=owner["headers"])
        assert r.status_code == 404, f"expected 404, got {r.status_code}: {r.text[:200]}"

    def test_canonical_archive_snapshots_200(self, owner):
        r = requests.get(f"{BASE_URL}/api/schedule/archive/snapshots", headers=owner["headers"])
        assert r.status_code == 200, r.text
        assert isinstance(r.json(), list)


# ---------- (2) Sequential PUT /api/auth/me (5x) — no E11000 ----------
class TestProfileSaveStability:
    def test_five_sequential_name_updates(self, owner):
        original_name = owner["user"]["name"]
        names = [f"Owner Iter6 {uuid.uuid4().hex[:4]}-{i}" for i in range(5)]
        try:
            for nm in names:
                r = requests.put(
                    f"{BASE_URL}/api/auth/me",
                    headers=owner["headers"],
                    json={"name": nm},
                )
                assert r.status_code == 200, f"PUT /me failed for '{nm}': {r.status_code} {r.text[:300]}"
                assert r.json()["name"] == nm
                # verify GET reflects it
                me = requests.get(f"{BASE_URL}/api/auth/me", headers=owner["headers"]).json()
                assert me["name"] == nm
        finally:
            # revert
            requests.put(f"{BASE_URL}/api/auth/me", headers=owner["headers"], json={"name": original_name})


# ---------- (3) Member creation: no email dup-key error ----------
class TestMembersNoEmailDupKey:
    def test_create_two_members_back_to_back(self, owner):
        created_ids = []
        try:
            for i in range(2):
                uname = f"iter6_{uuid.uuid4().hex[:6]}"
                r = requests.post(
                    f"{BASE_URL}/api/members",
                    headers=owner["headers"],
                    json={"username": uname, "password": "pw123456", "name": f"TEST_{uname}"},
                )
                assert r.status_code == 200, f"member {i} create failed: {r.status_code} {r.text[:300]}"
                body = r.json()
                created_ids.append(body["id"])
                # body must not include legacy email or it must be None/empty acceptable
                assert "email" not in body or body.get("email") in (None, ""), \
                    f"member create response leaks email: {body.get('email')!r}"
        finally:
            for mid in created_ids:
                requests.delete(f"{BASE_URL}/api/members/{mid}", headers=owner["headers"])


# ---------- (4) GET /api/auth/me must not include 'email' ----------
class TestMeNoEmailField:
    def test_me_no_email_key(self, owner):
        r = requests.get(f"{BASE_URL}/api/auth/me", headers=owner["headers"])
        assert r.status_code == 200
        data = r.json()
        assert "email" not in data, f"GET /me leaks 'email' field: {data.get('email')!r}"
        # essential v2 fields present
        for key in ("id", "username", "name", "permissions", "is_owner"):
            assert key in data, f"missing {key} in /me payload"
