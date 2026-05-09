"""
Iteration 8 (v2.2) regression tests:
  Hours edit-lock flow, multi-user same-date schedule, legacy index drop.

Flow tested end-to-end:
  1. Create test employee (lockTest) with EDIT_OWN_HOURS perm (default Employee role)
  2. Owner marks today as working for lockTest
  3. lockTest POST /schedule/hours → locked=true, edit_approved=false
  4. lockTest POST /schedule/hours again → 403 'Hours locked'
  5. lockTest POST /schedule/hours/request-edit → 200, edit_pending=true, notif created
  6. GET /api/notifications has the hours_edit_request with target_user_id/target_date
  7. Owner POST /schedule/hours/approve-edit → edit_approved=true, edit_pending=false; old notif deleted; new 'hours_edit_approved' notif added
  8. lockTest POST /schedule/hours → success again (locks again)
  9. lockTest POST /schedule/hours → 403 again
 10. /reject-edit clears edit_pending
 11. Two different users on same date both succeed (legacy index dropped)
"""
import os
import uuid
import time
import datetime as _dt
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


def _login(username, password):
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, f"login {username} failed: {r.status_code} {r.text}"
    return r.json()["access_token"]


def _headers(tok):
    return {"Authorization": f"Bearer {tok}"}


def _today():
    return _dt.date.today().isoformat()


@pytest.fixture(scope="module")
def owner_tok():
    return _login("owner", "owner123")


@pytest.fixture(scope="module")
def emp_user(owner_tok):
    """Create a fresh employee for the lock-flow test."""
    uname = f"locktest_{uuid.uuid4().hex[:6]}"
    pwd = "test1234"
    r = requests.post(
        f"{BASE_URL}/api/members",
        headers=_headers(owner_tok),
        json={"username": uname, "password": pwd, "name": f"LockTest {uname}", "role_ids": []},
    )
    assert r.status_code in (200, 201), f"member create failed: {r.status_code} {r.text}"
    m = r.json()
    user_id = m["id"]
    yield {"id": user_id, "username": uname, "password": pwd, "token": _login(uname, pwd)}
    # cleanup
    try:
        requests.delete(f"{BASE_URL}/api/members/{user_id}", headers=_headers(owner_tok))
    except Exception:
        pass


@pytest.fixture(scope="module")
def emp_user2(owner_tok):
    """Second employee for the multi-user same-date test."""
    uname = f"locktest2_{uuid.uuid4().hex[:6]}"
    pwd = "test1234"
    r = requests.post(
        f"{BASE_URL}/api/members",
        headers=_headers(owner_tok),
        json={"username": uname, "password": pwd, "name": f"LockTest2 {uname}", "role_ids": []},
    )
    assert r.status_code in (200, 201)
    m = r.json()
    yield {"id": m["id"], "username": uname, "password": pwd, "token": _login(uname, pwd)}
    try:
        requests.delete(f"{BASE_URL}/api/members/{m['id']}", headers=_headers(owner_tok))
    except Exception:
        pass


def _mark_working(owner_tok, user_id, date):
    r = requests.post(
        f"{BASE_URL}/api/schedule/day-status",
        headers=_headers(owner_tok),
        json={"user_id": user_id, "date": date, "status": "working"},
    )
    assert r.status_code == 200, f"mark working failed: {r.status_code} {r.text}"


class TestHoursEditLockFlow:
    def test_01_owner_marks_working(self, owner_tok, emp_user):
        _mark_working(owner_tok, emp_user["id"], _today())

    def test_02_employee_first_save_locks(self, emp_user):
        date = _today()
        r = requests.post(
            f"{BASE_URL}/api/schedule/hours",
            headers=_headers(emp_user["token"]),
            json={"date": date, "shift1_start": "09:00", "shift1_end": "13:00",
                  "shift2_start": "", "shift2_end": "", "note": ""},
        )
        assert r.status_code == 200, f"first save failed: {r.status_code} {r.text}"
        body = r.json()
        assert body.get("locked") is True, f"locked not true: {body}"
        assert body.get("edit_approved") is False
        assert body.get("shift1_start") == "09:00"
        assert body.get("shift1_end") == "13:00"

    def test_03_employee_second_save_blocked(self, emp_user):
        date = _today()
        r = requests.post(
            f"{BASE_URL}/api/schedule/hours",
            headers=_headers(emp_user["token"]),
            json={"date": date, "shift1_start": "10:00", "shift1_end": "14:00",
                  "shift2_start": "", "shift2_end": "", "note": ""},
        )
        assert r.status_code == 403, f"expected 403, got {r.status_code}: {r.text}"
        assert "locked" in r.text.lower()

    def test_04_request_edit_creates_pending_and_notification(self, emp_user, owner_tok):
        date = _today()
        r = requests.post(
            f"{BASE_URL}/api/schedule/hours/request-edit",
            headers=_headers(emp_user["token"]),
            json={"date": date},
        )
        assert r.status_code == 200, f"request-edit failed: {r.status_code} {r.text}"
        # GET notifications as owner — should contain hours_edit_request
        n = requests.get(f"{BASE_URL}/api/notifications", headers=_headers(owner_tok))
        assert n.status_code == 200
        notifs = n.json()
        match = [x for x in notifs if x.get("type") == "hours_edit_request"
                 and x.get("target_user_id") == emp_user["id"]
                 and x.get("target_date") == date]
        assert match, f"no hours_edit_request notif found for user {emp_user['id']} on {date}; got {len(notifs)} notifs"
        assert "id" in match[0]
        assert "_id" not in match[0], "raw _id leaks in notification response"

    def test_05_owner_approves_edit(self, owner_tok, emp_user):
        date = _today()
        # Locate the notification id
        n = requests.get(f"{BASE_URL}/api/notifications", headers=_headers(owner_tok))
        notif = next(x for x in n.json() if x.get("type") == "hours_edit_request"
                     and x.get("target_user_id") == emp_user["id"]
                     and x.get("target_date") == date)
        notif_id = notif["id"]

        r = requests.post(
            f"{BASE_URL}/api/schedule/hours/approve-edit",
            headers=_headers(owner_tok),
            json={"user_id": emp_user["id"], "date": date, "notification_id": notif_id},
        )
        assert r.status_code == 200, f"approve-edit failed: {r.status_code} {r.text}"

        # Original notif should be deleted; a new hours_edit_approved should exist
        n2 = requests.get(f"{BASE_URL}/api/notifications", headers=_headers(owner_tok))
        notifs2 = n2.json()
        assert not any(x["id"] == notif_id for x in notifs2), "original hours_edit_request notif should be deleted"
        approved = [x for x in notifs2 if x.get("type") == "hours_edit_approved"
                    and x.get("target_user_id") == emp_user["id"]
                    and x.get("target_date") == date]
        assert approved, "missing hours_edit_approved notification"

    def test_06_employee_can_save_after_approval_then_relocks(self, emp_user):
        date = _today()
        r = requests.post(
            f"{BASE_URL}/api/schedule/hours",
            headers=_headers(emp_user["token"]),
            json={"date": date, "shift1_start": "11:00", "shift1_end": "15:00",
                  "shift2_start": "", "shift2_end": "", "note": "after approval"},
        )
        assert r.status_code == 200, f"save after approval failed: {r.status_code} {r.text}"
        body = r.json()
        assert body.get("locked") is True
        assert body.get("edit_approved") is False  # consumed
        assert body.get("shift1_start") == "11:00"

        # Try again without new approval — must 403
        r2 = requests.post(
            f"{BASE_URL}/api/schedule/hours",
            headers=_headers(emp_user["token"]),
            json={"date": date, "shift1_start": "12:00", "shift1_end": "16:00",
                  "shift2_start": "", "shift2_end": "", "note": ""},
        )
        assert r2.status_code == 403, f"expected 403 after relock, got {r2.status_code}"

    def test_07_reject_edit_clears_pending(self, owner_tok, emp_user):
        date = _today()
        # Request again
        r = requests.post(
            f"{BASE_URL}/api/schedule/hours/request-edit",
            headers=_headers(emp_user["token"]),
            json={"date": date},
        )
        assert r.status_code == 200

        # Owner rejects
        rr = requests.post(
            f"{BASE_URL}/api/schedule/hours/reject-edit",
            headers=_headers(owner_tok),
            json={"user_id": emp_user["id"], "date": date},
        )
        assert rr.status_code == 200

        # Employee still cannot save (no approval granted)
        r2 = requests.post(
            f"{BASE_URL}/api/schedule/hours",
            headers=_headers(emp_user["token"]),
            json={"date": date, "shift1_start": "13:00", "shift1_end": "17:00",
                  "shift2_start": "", "shift2_end": "", "note": ""},
        )
        assert r2.status_code == 403, f"reject should NOT grant edit; got {r2.status_code}"


class TestMultiUserSameDate:
    def test_two_users_same_date_both_save(self, owner_tok, emp_user, emp_user2):
        date = _today()
        # emp_user already marked working in earlier test; just ensure
        _mark_working(owner_tok, emp_user["id"], date)
        _mark_working(owner_tok, emp_user2["id"], date)

        # Owner saves hours for both users on same date — should not error from legacy unique index
        for uid, label in [(emp_user["id"], "u1"), (emp_user2["id"], "u2")]:
            r = requests.post(
                f"{BASE_URL}/api/schedule/hours",
                headers=_headers(owner_tok),
                json={"user_id": uid, "date": date,
                      "shift1_start": "08:00", "shift1_end": "12:00",
                      "shift2_start": "", "shift2_end": "", "note": label},
            )
            assert r.status_code == 200, f"{label} owner-save failed: {r.status_code} {r.text}"


class TestRequestEditValidation:
    def test_request_edit_no_saved_hours_returns_404(self, owner_tok):
        # Create a fresh user, do NOT save any hours, attempt request-edit
        uname = f"locktest3_{uuid.uuid4().hex[:6]}"
        m = requests.post(
            f"{BASE_URL}/api/members",
            headers=_headers(owner_tok),
            json={"username": uname, "password": "test1234", "name": "LT3", "role_ids": []},
        ).json()
        try:
            tok = _login(uname, "test1234")
            r = requests.post(
                f"{BASE_URL}/api/schedule/hours/request-edit",
                headers=_headers(tok),
                json={"date": _today()},
            )
            assert r.status_code == 404
        finally:
            requests.delete(f"{BASE_URL}/api/members/{m['id']}", headers=_headers(owner_tok))


class TestPreviousV2EndpointsStillWork:
    def test_login_owner_by_username(self):
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"username": "owner", "password": "owner123"})
        assert r.status_code == 200
        assert "access_token" in r.json()

    def test_channels_returns_8(self, owner_tok):
        r = requests.get(f"{BASE_URL}/api/channels", headers=_headers(owner_tok))
        assert r.status_code == 200
        assert len(r.json()) == 8

    def test_notifications_endpoint(self, owner_tok):
        r = requests.get(f"{BASE_URL}/api/notifications", headers=_headers(owner_tok))
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    def test_inventory_list(self, owner_tok):
        r = requests.get(f"{BASE_URL}/api/inventory", headers=_headers(owner_tok))
        assert r.status_code == 200

    def test_archive_snapshots_list(self, owner_tok):
        r = requests.get(f"{BASE_URL}/api/schedule/archive/snapshots", headers=_headers(owner_tok))
        assert r.status_code == 200
