"""
Comprehensive backend tests for Discord-style Workspace API.
Covers: auth, roles, members, schedule, inventory, uploads, chat, notifications.
"""
import os
import io
import time
import uuid
import pytest
import requests
from datetime import datetime, timezone

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', 'https://greeting-app-4395.preview.emergentagent.com').rstrip('/')

OWNER_EMAIL = "owner@work.com"
OWNER_PASSWORD = "owner123"
EMP_EMAIL = "emp1@work.com"
EMP_PASSWORD = "emp123456"

TODAY = datetime.now(timezone.utc).strftime("%Y-%m-%d")
NOW = datetime.now(timezone.utc)


def _login(email, password):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, f"Login failed: {r.status_code} {r.text}"
    return r.json()["access_token"], r.json()["user"]


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


# ------------- Session-scoped fixtures -------------
@pytest.fixture(scope="session")
def owner_auth():
    token, user = _login(OWNER_EMAIL, OWNER_PASSWORD)
    return {"token": token, "user": user, "headers": _headers(token)}


@pytest.fixture(scope="session")
def emp_auth(owner_auth):
    # ensure employee exists
    r = requests.post(
        f"{BASE_URL}/api/members",
        headers=owner_auth["headers"],
        json={"email": EMP_EMAIL, "password": EMP_PASSWORD, "name": "Ahmed"},
    )
    # 200 if newly created, 400 already exists -> ignore
    token, user = _login(EMP_EMAIL, EMP_PASSWORD)
    return {"token": token, "user": user, "headers": _headers(token)}


# ------------------------- AUTH -------------------------
class TestAuth:
    def test_owner_login(self):
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": OWNER_EMAIL, "password": OWNER_PASSWORD})
        assert r.status_code == 200
        d = r.json()
        assert d["user"]["is_owner"] is True
        assert len(d["user"]["permissions"]) == 16
        assert "access_token" in d

    def test_invalid_login(self):
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": OWNER_EMAIL, "password": "wrong"})
        assert r.status_code == 401

    def test_me(self, owner_auth):
        r = requests.get(f"{BASE_URL}/api/auth/me", headers=owner_auth["headers"])
        assert r.status_code == 200
        d = r.json()
        assert d["email"] == OWNER_EMAIL
        assert d["is_owner"] is True
        assert len(d["permissions"]) == 16

    def test_me_no_token(self):
        r = requests.get(f"{BASE_URL}/api/auth/me")
        assert r.status_code == 401


# ------------------------- ROLES -------------------------
class TestRoles:
    def test_list_roles_default(self, owner_auth):
        r = requests.get(f"{BASE_URL}/api/roles", headers=owner_auth["headers"])
        assert r.status_code == 200
        roles = r.json()
        assert any(role["is_default"] and role["name"] == "Employee" for role in roles)

    def test_list_permissions(self, owner_auth):
        r = requests.get(f"{BASE_URL}/api/roles/permissions", headers=owner_auth["headers"])
        assert r.status_code == 200
        perms = r.json()
        assert len(perms) == 16
        for p in ["MANAGE_ROLES", "MANAGE_SCHEDULE", "EDIT_OWN_HOURS", "VIEW_INVENTORY",
                  "REQUEST_RESTOCK", "SEND_MESSAGES", "SEND_IMAGES", "SEND_VOICE",
                  "DELETE_MESSAGES", "VIEW_NOTIFICATIONS", "MANAGE_NOTIFICATIONS",
                  "MANAGE_INVENTORY", "MANAGE_MEMBERS", "MANAGE_CHANNELS", "VIEW_CHAT", "VIEW_SCHEDULE"]:
            assert p in perms

    def test_create_update_delete_role(self, owner_auth):
        # Create
        r = requests.post(f"{BASE_URL}/api/roles", headers=owner_auth["headers"],
                          json={"name": "TEST_Manager", "color": "#ff0000",
                                "permissions": ["MANAGE_SCHEDULE", "MANAGE_INVENTORY"]})
        assert r.status_code == 200
        role = r.json()
        rid = role["id"]
        assert role["name"] == "TEST_Manager"
        assert "MANAGE_SCHEDULE" in role["permissions"]

        # Update
        r2 = requests.put(f"{BASE_URL}/api/roles/{rid}", headers=owner_auth["headers"],
                          json={"name": "TEST_ManagerUpdated", "color": "#00ff00",
                                "permissions": ["MANAGE_SCHEDULE"]})
        assert r2.status_code == 200
        assert r2.json()["name"] == "TEST_ManagerUpdated"

        # Verify via list
        r3 = requests.get(f"{BASE_URL}/api/roles", headers=owner_auth["headers"])
        names = [x["name"] for x in r3.json()]
        assert "TEST_ManagerUpdated" in names

        # Delete
        r4 = requests.delete(f"{BASE_URL}/api/roles/{rid}", headers=owner_auth["headers"])
        assert r4.status_code == 200

    def test_cannot_delete_default(self, owner_auth):
        roles = requests.get(f"{BASE_URL}/api/roles", headers=owner_auth["headers"]).json()
        default = next(r for r in roles if r["is_default"])
        r = requests.delete(f"{BASE_URL}/api/roles/{default['id']}", headers=owner_auth["headers"])
        assert r.status_code == 400


# ------------------------- MEMBERS -------------------------
class TestMembers:
    def test_list_members_includes_owner(self, owner_auth):
        r = requests.get(f"{BASE_URL}/api/members", headers=owner_auth["headers"])
        assert r.status_code == 200
        emails = [m["email"] for m in r.json()]
        assert OWNER_EMAIL in emails

    def test_create_update_delete_member(self, owner_auth):
        unique = f"test_member_{uuid.uuid4().hex[:6]}@work.com"
        r = requests.post(f"{BASE_URL}/api/members", headers=owner_auth["headers"],
                          json={"email": unique, "password": "test1234", "name": "TEST_User"})
        assert r.status_code == 200
        m = r.json()
        mid = m["id"]
        # default role auto-assigned
        assert len(m["role_ids"]) >= 1

        # Update
        r2 = requests.put(f"{BASE_URL}/api/members/{mid}", headers=owner_auth["headers"],
                          json={"name": "TEST_Updated"})
        assert r2.status_code == 200
        assert r2.json()["name"] == "TEST_Updated"

        # Delete
        r3 = requests.delete(f"{BASE_URL}/api/members/{mid}", headers=owner_auth["headers"])
        assert r3.status_code == 200

    def test_cannot_modify_owner(self, owner_auth):
        owner_id = owner_auth["user"]["id"]
        r = requests.put(f"{BASE_URL}/api/members/{owner_id}", headers=owner_auth["headers"],
                         json={"name": "Hacked"})
        assert r.status_code == 400

    def test_emp_cannot_create_member(self, emp_auth):
        r = requests.post(f"{BASE_URL}/api/members", headers=emp_auth["headers"],
                          json={"email": "x@y.com", "password": "1234", "name": "x"})
        assert r.status_code == 403


# ------------------------- SCHEDULE -------------------------
class TestSchedule:
    def test_get_month_self(self, emp_auth):
        r = requests.get(f"{BASE_URL}/api/schedule/month",
                         params={"year": NOW.year, "month": NOW.month},
                         headers=emp_auth["headers"])
        assert r.status_code == 200
        d = r.json()
        assert d["is_self"] is True
        assert d["can_manage"] is False
        assert "days" in d and "hours" in d

    def test_owner_view_other(self, owner_auth, emp_auth):
        r = requests.get(f"{BASE_URL}/api/schedule/month",
                         params={"year": NOW.year, "month": NOW.month, "user_id": emp_auth["user"]["id"]},
                         headers=owner_auth["headers"])
        assert r.status_code == 200
        d = r.json()
        assert d["is_self"] is False
        assert d["can_manage"] is True
        assert d["target_user"]["id"] == emp_auth["user"]["id"]

    def test_emp_forced_self(self, owner_auth, emp_auth):
        # Employee passing user_id of owner should be forced to self
        r = requests.get(f"{BASE_URL}/api/schedule/month",
                         params={"year": NOW.year, "month": NOW.month, "user_id": owner_auth["user"]["id"]},
                         headers=emp_auth["headers"])
        assert r.status_code == 200
        assert r.json()["is_self"] is True

    def test_emp_cannot_set_day_status(self, emp_auth):
        r = requests.post(f"{BASE_URL}/api/schedule/day-status", headers=emp_auth["headers"],
                          json={"user_id": emp_auth["user"]["id"], "date": TODAY, "status": "working"})
        assert r.status_code == 403

    def test_owner_set_day_and_emp_save_hours(self, owner_auth, emp_auth):
        # Set day working
        r = requests.post(f"{BASE_URL}/api/schedule/day-status", headers=owner_auth["headers"],
                          json={"user_id": emp_auth["user"]["id"], "date": TODAY, "status": "working"})
        assert r.status_code == 200

        # Employee saves hours
        r2 = requests.post(f"{BASE_URL}/api/schedule/hours", headers=emp_auth["headers"],
                           json={"date": TODAY, "shift1_start": "09:00", "shift1_end": "15:00",
                                 "shift2_start": "18:00", "shift2_end": "23:00"})
        assert r2.status_code == 200
        assert r2.json()["shift1_start"] == "09:00"

        # Verify persisted via GET
        m = requests.get(f"{BASE_URL}/api/schedule/month",
                         params={"year": NOW.year, "month": NOW.month},
                         headers=emp_auth["headers"]).json()
        h = next((x for x in m["hours"] if x["date"] == TODAY), None)
        assert h is not None and h["shift1_start"] == "09:00"

    def test_owner_overwrite_emp_hours(self, owner_auth, emp_auth):
        r = requests.post(f"{BASE_URL}/api/schedule/hours", headers=owner_auth["headers"],
                          json={"user_id": emp_auth["user"]["id"], "date": TODAY,
                                "shift1_start": "10:00", "shift1_end": "14:00"})
        assert r.status_code == 200
        assert r.json()["shift1_start"] == "10:00"

    def test_hours_fail_when_not_working(self, owner_auth, emp_auth):
        # First clear day status (delete -> status absent)
        requests.delete(f"{BASE_URL}/api/schedule/day-status/{emp_auth['user']['id']}/{TODAY}",
                        headers=owner_auth["headers"])
        r = requests.post(f"{BASE_URL}/api/schedule/hours", headers=emp_auth["headers"],
                          json={"date": TODAY, "shift1_start": "09:00", "shift1_end": "15:00"})
        assert r.status_code == 400

    def test_clear_day_status(self, owner_auth, emp_auth):
        # set then clear
        requests.post(f"{BASE_URL}/api/schedule/day-status", headers=owner_auth["headers"],
                      json={"user_id": emp_auth["user"]["id"], "date": TODAY, "status": "working"})
        r = requests.delete(f"{BASE_URL}/api/schedule/day-status/{emp_auth['user']['id']}/{TODAY}",
                            headers=owner_auth["headers"])
        assert r.status_code == 200


# ------------------------- INVENTORY -------------------------
class TestInventory:
    def test_emp_cannot_create(self, emp_auth):
        r = requests.post(f"{BASE_URL}/api/inventory", headers=emp_auth["headers"],
                          json={"name": "TEST_Item", "status": "count", "quantity": 10})
        assert r.status_code == 403

    def test_inventory_crud_and_notify(self, owner_auth, emp_auth):
        # Create
        r = requests.post(f"{BASE_URL}/api/inventory", headers=owner_auth["headers"],
                          json={"name": "TEST_Coffee", "status": "count", "quantity": 10})
        assert r.status_code == 200
        item = r.json()
        iid = item["id"]
        assert item["name"] == "TEST_Coffee"
        assert item["quantity"] == 10

        # List visible to employee
        r2 = requests.get(f"{BASE_URL}/api/inventory", headers=emp_auth["headers"])
        assert r2.status_code == 200
        assert any(x["id"] == iid for x in r2.json())

        # Update
        r3 = requests.put(f"{BASE_URL}/api/inventory/{iid}", headers=owner_auth["headers"],
                          json={"name": "TEST_CoffeeUpd", "status": "in_stock"})
        assert r3.status_code == 200
        assert r3.json()["name"] == "TEST_CoffeeUpd"

        # Notify-empty by employee
        r4 = requests.post(f"{BASE_URL}/api/inventory/{iid}/notify-empty", headers=emp_auth["headers"])
        assert r4.status_code == 200
        notif = r4.json()
        assert notif["type"] == "inventory_out"
        assert notif["item_id"] == iid

        # Verify via /api/notifications
        r5 = requests.get(f"{BASE_URL}/api/notifications", headers=owner_auth["headers"])
        assert r5.status_code == 200
        assert any(n["item_id"] == iid for n in r5.json())

        # Cleanup item
        requests.delete(f"{BASE_URL}/api/inventory/{iid}", headers=owner_auth["headers"])


# ------------------------- UPLOAD -------------------------
class TestUploads:
    def test_upload_image(self, owner_auth):
        # Tiny PNG
        png = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c63600100000005000160a3260a0000000049454e44ae426082")
        files = {"file": ("test.png", io.BytesIO(png), "image/png")}
        r = requests.post(f"{BASE_URL}/api/upload/image", headers=owner_auth["headers"], files=files)
        assert r.status_code == 200
        url = r.json()["url"]
        assert url.startswith("/api/uploads/images/")
        # Fetch the uploaded file
        full = f"{BASE_URL}{url}"
        r2 = requests.get(full)
        assert r2.status_code == 200


# ------------------------- CHAT -------------------------
class TestChat:
    def test_send_text_and_list(self, emp_auth):
        r = requests.post(f"{BASE_URL}/api/chat/messages", headers=emp_auth["headers"],
                          json={"content": "TEST_hello"})
        assert r.status_code == 200
        mid = r.json()["id"]

        r2 = requests.get(f"{BASE_URL}/api/chat/messages", headers=emp_auth["headers"])
        assert r2.status_code == 200
        assert any(m["id"] == mid for m in r2.json())

        # Self-delete
        r3 = requests.delete(f"{BASE_URL}/api/chat/messages/{mid}", headers=emp_auth["headers"])
        assert r3.status_code == 200

    def test_other_user_delete_forbidden(self, owner_auth, emp_auth):
        # Owner posts then employee tries to delete -> 403 (employee lacks DELETE_MESSAGES)
        r = requests.post(f"{BASE_URL}/api/chat/messages", headers=owner_auth["headers"],
                          json={"content": "TEST_owner_msg"})
        mid = r.json()["id"]
        r2 = requests.delete(f"{BASE_URL}/api/chat/messages/{mid}", headers=emp_auth["headers"])
        assert r2.status_code == 403
        # cleanup
        requests.delete(f"{BASE_URL}/api/chat/messages/{mid}", headers=owner_auth["headers"])

    def test_owner_delete_with_perm(self, owner_auth, emp_auth):
        r = requests.post(f"{BASE_URL}/api/chat/messages", headers=emp_auth["headers"],
                          json={"content": "TEST_emp_msg"})
        mid = r.json()["id"]
        # Owner has DELETE_MESSAGES (implicit all perms)
        r2 = requests.delete(f"{BASE_URL}/api/chat/messages/{mid}", headers=owner_auth["headers"])
        assert r2.status_code == 200


# ------------------------- NOTIFICATIONS -------------------------
class TestNotifications:
    def test_list_and_read_and_delete(self, owner_auth, emp_auth):
        # Generate one via inventory
        r = requests.post(f"{BASE_URL}/api/inventory", headers=owner_auth["headers"],
                          json={"name": "TEST_Sugar", "status": "in_stock"})
        iid = r.json()["id"]
        requests.post(f"{BASE_URL}/api/inventory/{iid}/notify-empty", headers=emp_auth["headers"])

        # List
        ns = requests.get(f"{BASE_URL}/api/notifications", headers=owner_auth["headers"]).json()
        target = next((n for n in ns if n["item_id"] == iid), None)
        assert target is not None
        nid = target["id"]

        # Mark read
        r2 = requests.post(f"{BASE_URL}/api/notifications/{nid}/read", headers=owner_auth["headers"])
        assert r2.status_code == 200

        # Verify read=true
        ns2 = requests.get(f"{BASE_URL}/api/notifications", headers=owner_auth["headers"]).json()
        t2 = next(n for n in ns2 if n["id"] == nid)
        assert t2["read"] is True

        # Employee cannot delete (no MANAGE_NOTIFICATIONS)
        r3 = requests.delete(f"{BASE_URL}/api/notifications/{nid}", headers=emp_auth["headers"])
        assert r3.status_code == 403

        # Owner deletes
        r4 = requests.delete(f"{BASE_URL}/api/notifications/{nid}", headers=owner_auth["headers"])
        assert r4.status_code == 200

        # cleanup item
        requests.delete(f"{BASE_URL}/api/inventory/{iid}", headers=owner_auth["headers"])
