"""
Workspace v2 backend tests.
Covers: username login, profile update, avatar, channels, members CRUD + active toggle,
inventory channel filtering, bulk-notify, schedule view-all, archive snapshots + PDF,
notifications read tracking.
"""
import os
import io
import uuid
import time
import pytest
import requests
from datetime import datetime, timezone

def _read_frontend_env():
    p = "/app/frontend/.env"
    if os.path.isfile(p):
        for line in open(p):
            if line.startswith("REACT_APP_BACKEND_URL="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or _read_frontend_env() or "").rstrip("/")
assert BASE_URL, "REACT_APP_BACKEND_URL not configured"
OWNER_USERNAME = "owner"
OWNER_PASSWORD = "owner123"

NOW = datetime.now(timezone.utc)
TODAY = NOW.strftime("%Y-%m-%d")
YEAR = NOW.year
MONTH = NOW.month


# ---------- helpers ----------
def _login(username, password):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": username, "password": password})
    return r


def _h(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(scope="session")
def owner():
    r = _login(OWNER_USERNAME, OWNER_PASSWORD)
    assert r.status_code == 200, f"Owner login failed: {r.text}"
    body = r.json()
    return {"token": body["access_token"], "user": body["user"], "headers": _h(body["access_token"])}


@pytest.fixture(scope="session")
def channels(owner):
    r = requests.get(f"{BASE_URL}/api/channels", headers=owner["headers"])
    assert r.status_code == 200
    return {c["key"]: c for c in r.json()}


# ---------- AUTH / PROFILE ----------
class TestAuth:
    def test_login_username_returns_21_perms(self):
        r = _login(OWNER_USERNAME, OWNER_PASSWORD)
        assert r.status_code == 200
        data = r.json()
        assert "access_token" in data
        u = data["user"]
        assert u["username"] == "owner"
        assert u["is_owner"] is True
        assert len(u["permissions"]) == 21
        # spot-check some new v2 permissions
        for p in ["VIEW_ALL_SCHEDULES", "VIEW_ARCHIVE", "MANAGE_ARCHIVE", "APPROVE_REQUESTS", "MANAGE_USER_STATUS"]:
            assert p in u["permissions"], f"missing perm {p}"

    def test_login_invalid(self):
        r = _login("owner", "wrongpw")
        assert r.status_code == 401

    def test_update_me_name(self, owner):
        new_name = f"Owner Updated {uuid.uuid4().hex[:4]}"
        r = requests.put(f"{BASE_URL}/api/auth/me", headers=owner["headers"], json={"name": new_name})
        assert r.status_code == 200, r.text
        assert r.json()["name"] == new_name
        # verify via GET /me
        me = requests.get(f"{BASE_URL}/api/auth/me", headers=owner["headers"]).json()
        assert me["name"] == new_name

    def test_update_password_requires_current(self, owner):
        # Without current_password -> reject
        r = requests.put(
            f"{BASE_URL}/api/auth/me", headers=owner["headers"],
            json={"password": "newpw1234"}
        )
        assert r.status_code == 400

        # With wrong current_password -> reject
        r = requests.put(
            f"{BASE_URL}/api/auth/me", headers=owner["headers"],
            json={"password": "newpw1234", "current_password": "wrongone"}
        )
        assert r.status_code == 400

        # With correct current -> succeeds, then revert
        r = requests.put(
            f"{BASE_URL}/api/auth/me", headers=owner["headers"],
            json={"password": "tmp9999", "current_password": OWNER_PASSWORD}
        )
        assert r.status_code == 200
        # confirm new pw works
        r2 = _login(OWNER_USERNAME, "tmp9999")
        assert r2.status_code == 200
        # revert
        revert_token = r2.json()["access_token"]
        r3 = requests.put(
            f"{BASE_URL}/api/auth/me", headers=_h(revert_token),
            json={"password": OWNER_PASSWORD, "current_password": "tmp9999"}
        )
        assert r3.status_code == 200
        # ensure original password works again
        assert _login(OWNER_USERNAME, OWNER_PASSWORD).status_code == 200

    def test_upload_avatar(self, owner):
        # 1x1 PNG bytes
        png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
               b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\x00\x01"
               b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82")
        files = {"file": ("av.png", io.BytesIO(png), "image/png")}
        r = requests.post(f"{BASE_URL}/api/upload/avatar", headers=owner["headers"], files=files)
        assert r.status_code == 200, r.text
        assert "url" in r.json()
        # verify persisted
        me = requests.get(f"{BASE_URL}/api/auth/me", headers=owner["headers"]).json()
        assert me["avatar_url"] is not None


# ---------- CHANNELS ----------
class TestChannels:
    def test_eight_channels(self, channels):
        expected = {"schedule", "archive", "inventory_main", "inventory_alt",
                    "chat", "notifications", "members", "roles"}
        assert expected.issubset(set(channels.keys())), f"got {list(channels.keys())}"


# ---------- MEMBERS / ACTIVATION / DELETE CASCADE ----------
class TestMembers:
    @pytest.fixture(scope="class")
    def fresh_user(self, owner):
        uname = f"test_{uuid.uuid4().hex[:6]}"
        r = requests.post(
            f"{BASE_URL}/api/members", headers=owner["headers"],
            json={"username": uname, "password": "pass1234", "name": f"TEST_{uname}"}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        return {"id": body["id"], "username": uname, "password": "pass1234"}

    def test_create_and_login_new_user(self, fresh_user):
        r = _login(fresh_user["username"], fresh_user["password"])
        assert r.status_code == 200
        assert r.json()["user"]["username"] == fresh_user["username"]

    def test_deactivate_blocks_login(self, owner, fresh_user):
        r = requests.put(
            f"{BASE_URL}/api/members/{fresh_user['id']}/active",
            headers=owner["headers"], json={"is_active": False}
        )
        assert r.status_code == 200
        # login should now 403
        r2 = _login(fresh_user["username"], fresh_user["password"])
        assert r2.status_code == 403, f"expected 403, got {r2.status_code}: {r2.text}"

    def test_reactivate_allows_login(self, owner, fresh_user):
        r = requests.put(
            f"{BASE_URL}/api/members/{fresh_user['id']}/active",
            headers=owner["headers"], json={"is_active": True}
        )
        assert r.status_code == 200
        r2 = _login(fresh_user["username"], fresh_user["password"])
        assert r2.status_code == 200

    def test_delete_member_cascade(self, owner):
        # create disposable user
        uname = f"del_{uuid.uuid4().hex[:6]}"
        r = requests.post(
            f"{BASE_URL}/api/members", headers=owner["headers"],
            json={"username": uname, "password": "pw1234", "name": f"TEST_{uname}"}
        )
        uid = r.json()["id"]
        # create some hours for them
        requests.post(
            f"{BASE_URL}/api/schedule/hours", headers=owner["headers"],
            json={"user_id": uid, "date": TODAY, "shift1_start": "09:00", "shift1_end": "12:00"}
        )
        # delete
        d = requests.delete(f"{BASE_URL}/api/members/{uid}", headers=owner["headers"])
        assert d.status_code in (200, 204), d.text
        # verify gone
        members = requests.get(f"{BASE_URL}/api/members", headers=owner["headers"]).json()
        assert all(m["id"] != uid for m in members)


# ---------- INVENTORY (channel-aware) + BULK NOTIFY ----------
class TestInventory:
    def test_create_with_channel_and_filter(self, owner, channels):
        ch_main = channels["inventory_main"]["id"]
        ch_alt = channels["inventory_alt"]["id"]

        r1 = requests.post(
            f"{BASE_URL}/api/inventory", headers=owner["headers"],
            json={"name": f"TEST_main_{uuid.uuid4().hex[:4]}", "channel_id": ch_main, "status": "in_stock"}
        )
        assert r1.status_code == 200, r1.text
        item_main = r1.json()
        assert item_main["channel_id"] == ch_main

        r2 = requests.post(
            f"{BASE_URL}/api/inventory", headers=owner["headers"],
            json={"name": f"TEST_alt_{uuid.uuid4().hex[:4]}", "channel_id": ch_alt, "status": "in_stock"}
        )
        assert r2.status_code == 200
        item_alt = r2.json()

        # filter by channel
        only_main = requests.get(
            f"{BASE_URL}/api/inventory", headers=owner["headers"],
            params={"channel_id": ch_main}
        ).json()
        ids_main = [i["id"] for i in only_main]
        assert item_main["id"] in ids_main
        assert item_alt["id"] not in ids_main

    def test_bulk_notify_creates_one_grouped_notification(self, owner, channels):
        ch_main = channels["inventory_main"]["id"]
        # create 2 items
        ids = []
        for i in range(2):
            rr = requests.post(
                f"{BASE_URL}/api/inventory", headers=owner["headers"],
                json={"name": f"TEST_bulk_{i}_{uuid.uuid4().hex[:4]}",
                      "channel_id": ch_main, "status": "in_stock"}
            )
            ids.append(rr.json()["id"])

        # snapshot notifications count before
        before = requests.get(f"{BASE_URL}/api/notifications", headers=owner["headers"]).json()
        before_ids = {n["id"] for n in before}

        r = requests.post(
            f"{BASE_URL}/api/inventory/bulk-notify-empty", headers=owner["headers"],
            json={"item_ids": ids, "channel_id": ch_main, "message": "TEST bulk out"}
        )
        assert r.status_code == 200, r.text

        # all items now status=out
        items = requests.get(
            f"{BASE_URL}/api/inventory", headers=owner["headers"],
            params={"channel_id": ch_main}
        ).json()
        for iid in ids:
            it = next(x for x in items if x["id"] == iid)
            assert it["status"] == "out"

        # exactly one new notification with type=inventory_bulk_out and items array
        after = requests.get(f"{BASE_URL}/api/notifications", headers=owner["headers"]).json()
        new_notifs = [n for n in after if n["id"] not in before_ids]
        bulks = [n for n in new_notifs if n.get("type") == "inventory_bulk_out"]
        assert len(bulks) == 1, f"expected 1 bulk notif, got {len(bulks)}: {new_notifs}"
        assert isinstance(bulks[0].get("items"), list)
        assert len(bulks[0]["items"]) == 2


# ---------- VIEW_ALL_SCHEDULES via custom role ----------
class TestViewAllSchedules:
    def test_custom_role_view_all(self, owner):
        # create role with VIEW_SCHEDULE + VIEW_ALL_SCHEDULES + EDIT_OWN_HOURS
        rname = f"TEST_VAS_{uuid.uuid4().hex[:4]}"
        rr = requests.post(
            f"{BASE_URL}/api/roles", headers=owner["headers"],
            json={"name": rname, "color": "#ff0000", "position": 5,
                  "permissions": ["VIEW_SCHEDULE", "VIEW_ALL_SCHEDULES", "EDIT_OWN_HOURS"]}
        )
        assert rr.status_code == 200, rr.text
        role_id = rr.json()["id"]

        # create user with this role
        uname = f"vasuser_{uuid.uuid4().hex[:5]}"
        cu = requests.post(
            f"{BASE_URL}/api/members", headers=owner["headers"],
            json={"username": uname, "password": "pw1234",
                  "name": f"TEST_{uname}", "role_ids": [role_id]}
        )
        assert cu.status_code == 200, cu.text
        target_uid = cu.json()["id"]

        # login as new user
        login = _login(uname, "pw1234")
        assert login.status_code == 200
        usr_token = login.json()["access_token"]
        # confirm permissions list
        perms = login.json()["user"]["permissions"]
        assert "VIEW_ALL_SCHEDULES" in perms

        # GET schedule for owner (different user) using VIEW_ALL_SCHEDULES
        owner_id = owner["user"]["id"]
        r = requests.get(
            f"{BASE_URL}/api/schedule/month",
            headers=_h(usr_token),
            params={"year": YEAR, "month": MONTH, "user_id": owner_id}
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert data.get("read_only") is True
        assert data.get("is_self") is False

        # cleanup
        requests.delete(f"{BASE_URL}/api/members/{target_uid}", headers=owner["headers"])
        requests.delete(f"{BASE_URL}/api/roles/{role_id}", headers=owner["headers"])


# ---------- ARCHIVE ----------
class TestArchive:
    def test_save_versions_update_pdf(self, owner):
        owner_id = owner["user"]["id"]
        # save v1
        r1 = requests.post(
            f"{BASE_URL}/api/schedule/archive/save", headers=owner["headers"],
            json={"user_id": owner_id, "year": YEAR, "month": MONTH}
        )
        assert r1.status_code == 200, r1.text
        snap1 = r1.json()
        assert snap1["version"] == 1 or snap1["version"] >= 1
        # save again -> next version
        r2 = requests.post(
            f"{BASE_URL}/api/schedule/archive/save", headers=owner["headers"],
            json={"user_id": owner_id, "year": YEAR, "month": MONTH}
        )
        assert r2.status_code == 200
        snap2 = r2.json()
        assert snap2["version"] == snap1["version"] + 1

        # update last
        ru = requests.put(
            f"{BASE_URL}/api/schedule/archive/update/{snap2['id']}",
            headers=owner["headers"]
        )
        assert ru.status_code == 200, ru.text
        assert ru.json()["id"] == snap2["id"]

        # PDF
        rp = requests.get(
            f"{BASE_URL}/api/schedule/archive/snapshots/{snap2['id']}/pdf",
            headers=owner["headers"]
        )
        assert rp.status_code == 200
        assert rp.headers.get("content-type", "").startswith("application/pdf")
        assert len(rp.content) > 200
        assert rp.content[:4] == b"%PDF"

        # cleanup snapshots
        requests.delete(f"{BASE_URL}/api/schedule/archive/snapshots/{snap2['id']}", headers=owner["headers"])
        requests.delete(f"{BASE_URL}/api/schedule/archive/snapshots/{snap1['id']}", headers=owner["headers"])


# ---------- NOTIFICATIONS per-user read ----------
class TestNotifications:
    def test_unread_count_and_read_all(self, owner):
        # ensure there's at least one notification (bulk-notify created some earlier).
        # First read-all to clear, then create a fresh one.
        requests.post(f"{BASE_URL}/api/notifications/read-all", headers=owner["headers"])
        c0 = requests.get(f"{BASE_URL}/api/notifications/unread-count", headers=owner["headers"]).json()
        assert c0["count"] == 0

        # generate a new notification by creating + bulk-notifying an item
        chans = requests.get(f"{BASE_URL}/api/channels", headers=owner["headers"]).json()
        ch_main = next(c for c in chans if c["key"] == "inventory_main")["id"]
        ci = requests.post(
            f"{BASE_URL}/api/inventory", headers=owner["headers"],
            json={"name": f"TEST_notif_{uuid.uuid4().hex[:4]}",
                  "channel_id": ch_main, "status": "in_stock"}
        )
        item_id = ci.json()["id"]
        requests.post(
            f"{BASE_URL}/api/inventory/bulk-notify-empty", headers=owner["headers"],
            json={"item_ids": [item_id], "channel_id": ch_main, "message": "x"}
        )

        c1 = requests.get(f"{BASE_URL}/api/notifications/unread-count", headers=owner["headers"]).json()
        assert c1["count"] >= 1

        notifs = requests.get(f"{BASE_URL}/api/notifications", headers=owner["headers"]).json()
        assert len(notifs) >= 1
        for n in notifs:
            assert "read" in n and isinstance(n["read"], bool)

        # read-all should set count back to 0
        ra = requests.post(f"{BASE_URL}/api/notifications/read-all", headers=owner["headers"])
        assert ra.status_code == 200
        c2 = requests.get(f"{BASE_URL}/api/notifications/unread-count", headers=owner["headers"]).json()
        assert c2["count"] == 0
