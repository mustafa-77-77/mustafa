from dotenv import load_dotenv
from pathlib import Path
import os

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

from fastapi import FastAPI, APIRouter, HTTPException, Request, Response, Depends, WebSocket, WebSocketDisconnect, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.cors import CORSMiddleware
from motor.motor_asyncio import AsyncIOMotorClient
from pydantic import BaseModel, Field
from typing import List, Optional, Literal, Set
from datetime import datetime, timezone, timedelta
from bson import ObjectId
import bcrypt
import jwt
import logging
import uuid
import json
import shutil
import io

# ---------------- Mongo ----------------
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(mongo_url)
db = client[os.environ['DB_NAME']]

JWT_SECRET = os.environ['JWT_SECRET']
JWT_ALGO = "HS256"

UPLOAD_DIR = ROOT_DIR / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)
(UPLOAD_DIR / "images").mkdir(exist_ok=True)
(UPLOAD_DIR / "voice").mkdir(exist_ok=True)
(UPLOAD_DIR / "avatars").mkdir(exist_ok=True)
(UPLOAD_DIR / "archive").mkdir(exist_ok=True)

app = FastAPI()
api_router = APIRouter(prefix="/api")
app.mount("/api/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")

# ---------------- Permissions ----------------
PERMISSIONS = [
    "MANAGE_ROLES", "MANAGE_MEMBERS", "MANAGE_CHANNELS",
    "MANAGE_SCHEDULE", "EDIT_OWN_HOURS", "VIEW_SCHEDULE", "VIEW_ALL_SCHEDULES",
    "MANAGE_INVENTORY", "VIEW_INVENTORY", "REQUEST_RESTOCK",
    "VIEW_CHAT", "SEND_MESSAGES", "SEND_IMAGES", "SEND_VOICE", "DELETE_MESSAGES",
    "VIEW_NOTIFICATIONS", "MANAGE_NOTIFICATIONS",
    "VIEW_ARCHIVE", "MANAGE_ARCHIVE",
    "APPROVE_REQUESTS", "MANAGE_USER_STATUS",
]

DEFAULT_EMPLOYEE_PERMISSIONS = [
    "EDIT_OWN_HOURS", "VIEW_SCHEDULE",
    "VIEW_INVENTORY", "REQUEST_RESTOCK",
    "VIEW_CHAT", "SEND_MESSAGES", "SEND_IMAGES", "SEND_VOICE",
    "VIEW_NOTIFICATIONS", "VIEW_ARCHIVE",
]

# ---------------- Helpers ----------------
def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")

def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False

def create_access_token(user_id: str) -> str:
    return jwt.encode({"sub": user_id, "exp": datetime.now(timezone.utc) + timedelta(hours=12), "type": "access"}, JWT_SECRET, algorithm=JWT_ALGO)

def create_refresh_token(user_id: str) -> str:
    return jwt.encode({"sub": user_id, "exp": datetime.now(timezone.utc) + timedelta(days=7), "type": "refresh"}, JWT_SECRET, algorithm=JWT_ALGO)

def serialize_user(u: dict, perms: Optional[Set[str]] = None) -> dict:
    out = {
        "id": str(u["_id"]),
        "username": u.get("username") or "",
        "name": u.get("name", ""),
        "is_owner": bool(u.get("is_owner", False)),
        "role_ids": [str(r) for r in u.get("role_ids", [])],
        "avatar_url": u.get("avatar_url"),
        "is_active": u.get("is_active", True),
        "deactivated_until": u.get("deactivated_until"),
        "permissions": list(perms) if perms is not None else None,
    }
    return out

def serialize_role(r: dict) -> dict:
    return {
        "id": str(r["_id"]),
        "name": r["name"],
        "color": r.get("color", "#6366F1"),
        "position": r.get("position", 0),
        "permissions": r.get("permissions", []),
        "is_default": bool(r.get("is_default", False)),
    }

async def collect_user_perms(user: dict) -> Set[str]:
    if user.get("is_owner"):
        return set(PERMISSIONS)
    role_ids = user.get("role_ids", []) or []
    if not role_ids:
        return set()
    oids = []
    for rid in role_ids:
        try:
            oids.append(ObjectId(rid))
        except Exception:
            pass
    perms: Set[str] = set()
    async for r in db.roles.find({"_id": {"$in": oids}}):
        for p in r.get("permissions", []):
            perms.add(p)
    return perms

def is_user_active(u: dict) -> bool:
    if not u.get("is_active", True):
        # check deactivated_until
        until = u.get("deactivated_until")
        if until:
            try:
                until_dt = datetime.fromisoformat(until)
                if datetime.now(timezone.utc) >= until_dt:
                    return True  # auto-reactivated
            except Exception:
                pass
        return False
    return True

async def get_current_user(request: Request) -> dict:
    token = request.cookies.get("access_token")
    if not token:
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:]
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
        if payload.get("type") != "access":
            raise HTTPException(status_code=401, detail="Invalid token type")
        user = await db.users.find_one({"_id": ObjectId(payload["sub"])})
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        if not is_user_active(user):
            raise HTTPException(status_code=403, detail="Account deactivated")
        return user
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

def require_perm(perm: str):
    async def _dep(user: dict = Depends(get_current_user)) -> dict:
        perms = await collect_user_perms(user)
        if perm not in perms:
            raise HTTPException(status_code=403, detail=f"Missing permission: {perm}")
        return user
    return _dep

def set_auth_cookies(response: Response, access: str, refresh: str):
    response.set_cookie("access_token", access, httponly=True, secure=True, samesite="lax", max_age=60 * 60 * 12, path="/")
    response.set_cookie("refresh_token", refresh, httponly=True, secure=True, samesite="lax", max_age=60 * 60 * 24 * 7, path="/")

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

# ---------------- Models ----------------
class LoginIn(BaseModel):
    username: str
    password: str

class CreateMemberIn(BaseModel):
    username: str = Field(min_length=2, max_length=40)
    password: str = Field(min_length=4)
    name: str = Field(min_length=1)
    role_ids: List[str] = []

class UpdateMemberIn(BaseModel):
    username: Optional[str] = None
    name: Optional[str] = None
    password: Optional[str] = None
    role_ids: Optional[List[str]] = None

class UpdateMeIn(BaseModel):
    name: Optional[str] = None
    username: Optional[str] = None
    password: Optional[str] = None  # current pw must be checked separately
    current_password: Optional[str] = None
    avatar_url: Optional[str] = None

class DeactivateIn(BaseModel):
    is_active: bool
    deactivated_until: Optional[str] = None  # ISO datetime

class RoleIn(BaseModel):
    name: str = Field(min_length=1)
    color: str = "#6366F1"
    position: int = 0
    permissions: List[str] = []

class DayStatusIn(BaseModel):
    user_id: str
    date: str
    status: Literal["working", "off"]

class HoursEditRequestIn(BaseModel):
    date: str

class WorkHoursIn(BaseModel):
    user_id: Optional[str] = None
    date: str
    shift1_start: Optional[str] = None
    shift1_end: Optional[str] = None
    shift2_start: Optional[str] = None
    shift2_end: Optional[str] = None
    note: Optional[str] = None

class InventoryItemIn(BaseModel):
    channel_id: Optional[str] = None
    name: str = Field(min_length=1)
    image_url: Optional[str] = None
    quantity: Optional[int] = None
    status: Literal["in_stock", "out", "count"] = "in_stock"
    notes: Optional[str] = None

class BulkNotifyIn(BaseModel):
    item_ids: List[str]
    channel_id: Optional[str] = None
    message: Optional[str] = None

class ChatTextIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)

class ArchiveSaveIn(BaseModel):
    user_id: str
    year: int
    month: int

# ---------------- WS ----------------
class WSManager:
    def __init__(self):
        self.active: List[WebSocket] = []
    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)
    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)
    async def broadcast(self, message: dict):
        dead = []
        data = json.dumps(message, default=str)
        for ws in self.active:
            try:
                await ws.send_text(data)
            except Exception:
                dead.append(ws)
        for d in dead:
            self.disconnect(d)
ws_manager = WSManager()

# ---------------- Auth ----------------
@api_router.post("/auth/login")
async def login(payload: LoginIn, response: Response):
    uname = payload.username.strip().lower()
    user = await db.users.find_one({"username": uname})
    if not user or not verify_password(payload.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid username or password")
    if not is_user_active(user):
        raise HTTPException(status_code=403, detail="Account deactivated")
    uid = str(user["_id"])
    access = create_access_token(uid)
    refresh = create_refresh_token(uid)
    set_auth_cookies(response, access, refresh)
    perms = await collect_user_perms(user)
    return {"user": serialize_user(user, perms), "access_token": access}

@api_router.post("/auth/logout")
async def logout(response: Response):
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("refresh_token", path="/")
    return {"ok": True}

@api_router.get("/auth/me")
async def me(user: dict = Depends(get_current_user)):
    perms = await collect_user_perms(user)
    return serialize_user(user, perms)

@api_router.put("/auth/me")
async def update_me(payload: UpdateMeIn, user: dict = Depends(get_current_user)):
    update = {}
    if payload.name is not None and payload.name.strip():
        update["name"] = payload.name.strip()
    if payload.avatar_url is not None:
        update["avatar_url"] = payload.avatar_url or None
    if payload.username is not None and payload.username.strip():
        new_un = payload.username.strip().lower()
        if new_un != user.get("username"):
            existing = await db.users.find_one({"username": new_un, "_id": {"$ne": user["_id"]}})
            if existing:
                raise HTTPException(400, "Username already taken")
            update["username"] = new_un
    if payload.password:
        if not payload.current_password or not verify_password(payload.current_password, user["password_hash"]):
            raise HTTPException(400, "Current password required and must match")
        if len(payload.password) < 4:
            raise HTTPException(400, "Password too short")
        update["password_hash"] = hash_password(payload.password)
    if update:
        await db.users.update_one({"_id": user["_id"]}, {"$set": update})
    fresh = await db.users.find_one({"_id": user["_id"]})
    perms = await collect_user_perms(fresh)
    return serialize_user(fresh, perms)

# ---------------- Roles ----------------
@api_router.get("/roles")
async def list_roles(user: dict = Depends(get_current_user)):
    rs = await db.roles.find({}).sort([("position", -1), ("created_at", 1)]).to_list(500)
    return [serialize_role(r) for r in rs]

@api_router.get("/roles/permissions")
async def list_permissions(user: dict = Depends(get_current_user)):
    return PERMISSIONS

@api_router.post("/roles")
async def create_role(payload: RoleIn, _: dict = Depends(require_perm("MANAGE_ROLES"))):
    invalid = [p for p in payload.permissions if p not in PERMISSIONS]
    if invalid:
        raise HTTPException(400, f"Invalid permissions: {invalid}")
    doc = {
        "name": payload.name.strip(),
        "color": payload.color,
        "position": int(payload.position or 0),
        "permissions": list(set(payload.permissions)),
        "is_default": False,
        "created_at": now_iso(),
    }
    res = await db.roles.insert_one(doc)
    r = await db.roles.find_one({"_id": res.inserted_id})
    return serialize_role(r)

@api_router.put("/roles/{role_id}")
async def update_role(role_id: str, payload: RoleIn, _: dict = Depends(require_perm("MANAGE_ROLES"))):
    try:
        oid = ObjectId(role_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    invalid = [p for p in payload.permissions if p not in PERMISSIONS]
    if invalid:
        raise HTTPException(400, f"Invalid permissions: {invalid}")
    await db.roles.update_one({"_id": oid}, {"$set": {
        "name": payload.name.strip(),
        "color": payload.color,
        "position": int(payload.position or 0),
        "permissions": list(set(payload.permissions)),
    }})
    r = await db.roles.find_one({"_id": oid})
    if not r:
        raise HTTPException(404, "Role not found")
    return serialize_role(r)

@api_router.delete("/roles/{role_id}")
async def delete_role(role_id: str, _: dict = Depends(require_perm("MANAGE_ROLES"))):
    try:
        oid = ObjectId(role_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    r = await db.roles.find_one({"_id": oid})
    if not r:
        raise HTTPException(404, "Role not found")
    if r.get("is_default"):
        raise HTTPException(400, "Cannot delete the default role")
    await db.roles.delete_one({"_id": oid})
    await db.users.update_many({}, {"$pull": {"role_ids": role_id}})
    return {"ok": True}

# ---------------- Members ----------------
@api_router.get("/members")
async def list_members(user: dict = Depends(get_current_user)):
    users = await db.users.find({}).to_list(500)
    out = []
    for u in users:
        perms = await collect_user_perms(u)
        out.append(serialize_user(u, perms))
    return out

@api_router.post("/members")
async def create_member(payload: CreateMemberIn, _: dict = Depends(require_perm("MANAGE_MEMBERS"))):
    uname = payload.username.strip().lower()
    if not uname.replace("_", "").replace(".", "").isalnum():
        raise HTTPException(400, "Username must contain only letters, digits, _ or .")
    existing = await db.users.find_one({"username": uname})
    if existing:
        raise HTTPException(400, "Username already exists")
    valid_role_ids = []
    for rid in payload.role_ids:
        try:
            r = await db.roles.find_one({"_id": ObjectId(rid)})
            if r:
                valid_role_ids.append(rid)
        except Exception:
            pass
    if not valid_role_ids:
        default_role = await db.roles.find_one({"is_default": True})
        if default_role:
            valid_role_ids = [str(default_role["_id"])]
    doc = {
        "username": uname,
        "password_hash": hash_password(payload.password),
        "name": payload.name.strip(),
        "is_owner": False,
        "is_active": True,
        "role_ids": valid_role_ids,
        "avatar_url": None,
        "created_at": now_iso(),
    }
    res = await db.users.insert_one(doc)
    u = await db.users.find_one({"_id": res.inserted_id})
    return serialize_user(u, await collect_user_perms(u))

@api_router.put("/members/{user_id}")
async def update_member(user_id: str, payload: UpdateMemberIn, _: dict = Depends(require_perm("MANAGE_MEMBERS"))):
    try:
        oid = ObjectId(user_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    target = await db.users.find_one({"_id": oid})
    if not target:
        raise HTTPException(404, "Member not found")
    if target.get("is_owner"):
        raise HTTPException(400, "Cannot modify owner via members API")
    update: dict = {}
    if payload.name is not None and payload.name.strip():
        update["name"] = payload.name.strip()
    if payload.username is not None and payload.username.strip():
        new_un = payload.username.strip().lower()
        if new_un != target.get("username"):
            existing = await db.users.find_one({"username": new_un, "_id": {"$ne": oid}})
            if existing:
                raise HTTPException(400, "Username already taken")
            update["username"] = new_un
    if payload.password is not None and len(payload.password) >= 4:
        update["password_hash"] = hash_password(payload.password)
    if payload.role_ids is not None:
        valid = []
        for rid in payload.role_ids:
            try:
                r = await db.roles.find_one({"_id": ObjectId(rid)})
                if r:
                    valid.append(rid)
            except Exception:
                pass
        update["role_ids"] = valid
    if update:
        await db.users.update_one({"_id": oid}, {"$set": update})
    u = await db.users.find_one({"_id": oid})
    return serialize_user(u, await collect_user_perms(u))

@api_router.put("/members/{user_id}/active")
async def set_member_active(user_id: str, payload: DeactivateIn, _: dict = Depends(require_perm("MANAGE_USER_STATUS"))):
    try:
        oid = ObjectId(user_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    target = await db.users.find_one({"_id": oid})
    if not target:
        raise HTTPException(404, "Member not found")
    if target.get("is_owner"):
        raise HTTPException(400, "Cannot deactivate owner")
    update = {"is_active": bool(payload.is_active)}
    if not payload.is_active and payload.deactivated_until:
        update["deactivated_until"] = payload.deactivated_until
    elif payload.is_active:
        update["deactivated_until"] = None
    await db.users.update_one({"_id": oid}, {"$set": update})
    u = await db.users.find_one({"_id": oid})
    return serialize_user(u, await collect_user_perms(u))

@api_router.delete("/members/{user_id}")
async def delete_member(user_id: str, _: dict = Depends(require_perm("MANAGE_MEMBERS"))):
    try:
        oid = ObjectId(user_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    u = await db.users.find_one({"_id": oid})
    if not u:
        raise HTTPException(404, "Member not found")
    if u.get("is_owner"):
        raise HTTPException(400, "Cannot delete owner")
    # Cascade clean
    await db.users.delete_one({"_id": oid})
    await db.work_hours.delete_many({"user_id": user_id})
    await db.day_status.delete_many({"user_id": user_id})
    await db.requests.delete_many({"$or": [{"from_user_id": user_id}, {"target_user_id": user_id}]})
    await db.archive_snapshots.delete_many({"user_id": user_id})
    return {"ok": True}

# ---------------- Channels ----------------
async def get_channel(channel_id: str):
    try:
        return await db.channels.find_one({"_id": ObjectId(channel_id)})
    except Exception:
        return None

@api_router.get("/channels")
async def list_channels(user: dict = Depends(get_current_user)):
    chs = await db.channels.find({}).sort("position", 1).to_list(100)
    return [{
        "id": str(c["_id"]),
        "key": c.get("key"),
        "name": c["name"],
        "type": c["type"],
        "position": c.get("position", 0),
        "is_default": bool(c.get("is_default", False)),
        "icon": c.get("icon"),
    } for c in chs]

class ChannelUpdateIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)

@api_router.put("/channels/{channel_id}")
async def rename_channel(channel_id: str, payload: ChannelUpdateIn, _: dict = Depends(require_perm("MANAGE_CHANNELS"))):
    try:
        oid = ObjectId(channel_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    ch = await db.channels.find_one({"_id": oid})
    if not ch:
        raise HTTPException(404, "Channel not found")
    await db.channels.update_one({"_id": oid}, {"$set": {"name": payload.name.strip()}})
    fresh = await db.channels.find_one({"_id": oid})
    return {
        "id": str(fresh["_id"]),
        "key": fresh.get("key"),
        "name": fresh["name"],
        "type": fresh["type"],
        "position": fresh.get("position", 0),
        "is_default": bool(fresh.get("is_default", False)),
    }

# ---------------- Schedule ----------------
def month_range(year: int, month: int):
    start = f"{year:04d}-{month:02d}-01"
    if month == 12:
        end = f"{year+1:04d}-01-01"
    else:
        end = f"{year:04d}-{month+1:02d}-01"
    return start, end

@api_router.get("/schedule/month")
async def get_month_schedule(year: int, month: int, user_id: Optional[str] = None, current: dict = Depends(get_current_user)):
    perms = await collect_user_perms(current)
    can_manage = "MANAGE_SCHEDULE" in perms
    can_view_all = "VIEW_ALL_SCHEDULES" in perms

    if user_id and (can_manage or can_view_all):
        target_id = user_id
    else:
        target_id = str(current["_id"])

    try:
        target_oid = ObjectId(target_id)
    except Exception:
        raise HTTPException(400, "Invalid user_id")
    target = await db.users.find_one({"_id": target_oid})
    if not target:
        raise HTTPException(404, "User not found")

    start, end = month_range(year, month)
    days = await db.day_status.find({"user_id": target_id, "date": {"$gte": start, "$lt": end}}, {"_id": 0}).to_list(500)
    hours = await db.work_hours.find({"user_id": target_id, "date": {"$gte": start, "$lt": end}}, {"_id": 0}).to_list(2000)

    is_self = target_id == str(current["_id"])
    can_edit_status = can_manage
    can_edit_hours = can_manage or (is_self and "EDIT_OWN_HOURS" in perms)
    read_only = (not is_self) and (not can_manage)

    return {
        "year": year, "month": month,
        "target_user": {"id": target_id, "name": target.get("name", ""), "username": target.get("username", ""), "avatar_url": target.get("avatar_url")},
        "days": days,
        "hours": hours,
        "can_manage": can_manage,
        "can_edit_status": can_edit_status,
        "can_edit_hours": can_edit_hours,
        "is_self": is_self,
        "read_only": read_only,
    }

@api_router.post("/schedule/day-status")
async def set_day_status(payload: DayStatusIn, _: dict = Depends(require_perm("MANAGE_SCHEDULE"))):
    try:
        datetime.strptime(payload.date, "%Y-%m-%d")
        ObjectId(payload.user_id)
    except Exception:
        raise HTTPException(400, "Invalid input")
    user = await db.users.find_one({"_id": ObjectId(payload.user_id)})
    if not user:
        raise HTTPException(404, "User not found")
    await db.day_status.update_one(
        {"user_id": payload.user_id, "date": payload.date},
        {"$set": {"user_id": payload.user_id, "date": payload.date, "status": payload.status, "updated_at": now_iso()}},
        upsert=True,
    )
    return {"ok": True}

@api_router.delete("/schedule/day-status/{user_id}/{date}")
async def clear_day_status(user_id: str, date: str, _: dict = Depends(require_perm("MANAGE_SCHEDULE"))):
    await db.day_status.delete_one({"user_id": user_id, "date": date})
    return {"ok": True}

@api_router.post("/schedule/hours")
async def upsert_hours(payload: WorkHoursIn, current: dict = Depends(get_current_user)):
    perms = await collect_user_perms(current)
    can_manage = "MANAGE_SCHEDULE" in perms
    try:
        datetime.strptime(payload.date, "%Y-%m-%d")
    except ValueError:
        raise HTTPException(400, "Invalid date format")
    target_id = payload.user_id if (payload.user_id and can_manage) else str(current["_id"])
    if target_id != str(current["_id"]) and not can_manage:
        raise HTTPException(403, "Forbidden")
    if target_id == str(current["_id"]) and not can_manage and "EDIT_OWN_HOURS" not in perms:
        raise HTTPException(403, "Missing EDIT_OWN_HOURS")
    ds = await db.day_status.find_one({"user_id": target_id, "date": payload.date})
    if not ds or ds.get("status") != "working":
        raise HTTPException(400, "Day is not marked as working for this user")

    # Edit-lock logic: if employee tries to overwrite EXISTING saved hours and not approved → 403
    existing = await db.work_hours.find_one({"user_id": target_id, "date": payload.date})
    is_self_edit = (target_id == str(current["_id"])) and not can_manage
    if is_self_edit and existing and existing.get("locked", False) and not existing.get("edit_approved", False):
        raise HTTPException(403, "Hours locked - request edit approval first")

    target = await db.users.find_one({"_id": ObjectId(target_id)})
    if not target:
        raise HTTPException(404, "User not found")
    doc = {
        "user_id": target_id,
        "user_name": target.get("name", ""),
        "date": payload.date,
        "shift1_start": payload.shift1_start,
        "shift1_end": payload.shift1_end,
        "shift2_start": payload.shift2_start,
        "shift2_end": payload.shift2_end,
        "note": payload.note,
        "locked": True,                # always lock after save
        "edit_approved": False,        # consume the approval
        "edit_pending": False,
        "updated_at": now_iso(),
    }
    await db.work_hours.update_one({"user_id": target_id, "date": payload.date}, {"$set": doc}, upsert=True)
    out = {**{k: v for k, v in doc.items()}}
    return out

@api_router.post("/schedule/hours/request-edit")
async def request_hours_edit(payload: HoursEditRequestIn, current: dict = Depends(get_current_user)):
    perms = await collect_user_perms(current)
    if "EDIT_OWN_HOURS" not in perms and "MANAGE_SCHEDULE" not in perms:
        raise HTTPException(403, "Forbidden")
    user_id = str(current["_id"])
    existing = await db.work_hours.find_one({"user_id": user_id, "date": payload.date})
    if not existing:
        raise HTTPException(404, "No saved hours for this date")
    if existing.get("edit_approved"):
        raise HTTPException(400, "Already approved — you can edit now")
    # mark pending
    await db.work_hours.update_one(
        {"user_id": user_id, "date": payload.date},
        {"$set": {"edit_pending": True}}
    )
    # create notification
    notif = {
        "type": "hours_edit_request",
        "title": "Hours edit request",
        "message": f"{current.get('name','')} requests permission to edit hours for {payload.date}",
        "from_user_id": user_id,
        "from_user_name": current.get("name", ""),
        "target_user_id": user_id,  # the user whose hours need editing
        "target_date": payload.date,
        "read_by": [],
        "created_at": now_iso(),
    }
    res = await db.notifications.insert_one(notif)
    notif["id"] = str(res.inserted_id)
    notif.pop("_id", None)
    await ws_manager.broadcast({"type": "notification", "data": notif})
    return {"ok": True}

class ApproveEditIn(BaseModel):
    user_id: str
    date: str
    notification_id: Optional[str] = None

@api_router.post("/schedule/hours/approve-edit")
async def approve_hours_edit(payload: ApproveEditIn, current: dict = Depends(require_perm("APPROVE_REQUESTS"))):
    res = await db.work_hours.update_one(
        {"user_id": payload.user_id, "date": payload.date},
        {"$set": {"edit_approved": True, "edit_pending": False, "edit_approved_by": str(current["_id"]), "edit_approved_at": now_iso()}}
    )
    if res.matched_count == 0:
        raise HTTPException(404, "Hours not found")
    if payload.notification_id:
        try:
            await db.notifications.delete_one({"_id": ObjectId(payload.notification_id)})
        except Exception:
            pass
    # Notify the requesting employee
    notif_to_emp = {
        "type": "hours_edit_approved",
        "title": "Edit approved",
        "message": f"You can now edit hours for {payload.date} (one-time)",
        "from_user_id": str(current["_id"]),
        "from_user_name": current.get("name", ""),
        "target_user_id": payload.user_id,
        "target_date": payload.date,
        "read_by": [],
        "created_at": now_iso(),
    }
    rr = await db.notifications.insert_one(notif_to_emp)
    notif_to_emp["id"] = str(rr.inserted_id)
    notif_to_emp.pop("_id", None)
    await ws_manager.broadcast({"type": "notification", "data": notif_to_emp})
    await ws_manager.broadcast({"type": "hours_unlocked", "data": {"user_id": payload.user_id, "date": payload.date}})
    return {"ok": True}

@api_router.post("/schedule/hours/reject-edit")
async def reject_hours_edit(payload: ApproveEditIn, current: dict = Depends(require_perm("APPROVE_REQUESTS"))):
    await db.work_hours.update_one(
        {"user_id": payload.user_id, "date": payload.date},
        {"$set": {"edit_pending": False}}
    )
    if payload.notification_id:
        try:
            await db.notifications.delete_one({"_id": ObjectId(payload.notification_id)})
        except Exception:
            pass
    return {"ok": True}

@api_router.delete("/schedule/hours/{user_id}/{date}")
async def delete_hours(user_id: str, date: str, current: dict = Depends(get_current_user)):
    perms = await collect_user_perms(current)
    if user_id != str(current["_id"]) and "MANAGE_SCHEDULE" not in perms:
        raise HTTPException(403, "Forbidden")
    if user_id == str(current["_id"]) and "EDIT_OWN_HOURS" not in perms and "MANAGE_SCHEDULE" not in perms:
        raise HTTPException(403, "Missing permission")
    await db.work_hours.delete_one({"user_id": user_id, "date": date})
    return {"ok": True}

# ---------------- Archive ----------------
def calc_minutes(s, e):
    if not s or not e: return 0
    try:
        sh, sm = map(int, s.split(":"))
        eh, em = map(int, e.split(":"))
        ss = sh*60+sm; ee = eh*60+em
        if ee < ss: ee += 24*60
        return max(0, ee-ss)
    except Exception:
        return 0

async def build_snapshot_data(user_id: str, year: int, month: int) -> dict:
    start, end = month_range(year, month)
    days = await db.day_status.find({"user_id": user_id, "date": {"$gte": start, "$lt": end}}, {"_id": 0}).to_list(500)
    hours = await db.work_hours.find({"user_id": user_id, "date": {"$gte": start, "$lt": end}}, {"_id": 0}).to_list(2000)
    total_min = 0
    days_worked = 0
    days_off = 0
    by_date = {h["date"]: h for h in hours}
    status_by_date = {d["date"]: d["status"] for d in days}
    for date, st in status_by_date.items():
        if st == "working":
            days_worked += 1
            h = by_date.get(date)
            if h:
                total_min += calc_minutes(h.get("shift1_start"), h.get("shift1_end"))
                total_min += calc_minutes(h.get("shift2_start"), h.get("shift2_end"))
        elif st == "off":
            days_off += 1
    return {
        "days": days, "hours": hours,
        "totals": {"total_minutes": total_min, "days_worked": days_worked, "days_off": days_off},
    }

@api_router.post("/schedule/archive/save")
async def archive_save_new(payload: ArchiveSaveIn, current: dict = Depends(require_perm("MANAGE_ARCHIVE"))):
    user = await db.users.find_one({"_id": ObjectId(payload.user_id)})
    if not user:
        raise HTTPException(404, "User not found")
    snap_data = await build_snapshot_data(payload.user_id, payload.year, payload.month)
    # find latest version for this user/year/month
    latest = await db.archive_snapshots.find_one(
        {"user_id": payload.user_id, "year": payload.year, "month": payload.month},
        sort=[("version", -1)],
    )
    version = (latest["version"] + 1) if latest else 1
    doc = {
        "user_id": payload.user_id,
        "user_name": user.get("name", ""),
        "username": user.get("username", ""),
        "year": payload.year, "month": payload.month,
        "version": version,
        "data": snap_data,
        "saved_by": str(current["_id"]),
        "saved_by_name": current.get("name", ""),
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    res = await db.archive_snapshots.insert_one(doc)
    out = {**doc, "id": str(res.inserted_id)}
    out.pop("_id", None)
    await ws_manager.broadcast({"type": "archive", "data": out})
    return out

@api_router.put("/schedule/archive/update/{snapshot_id}")
async def archive_update(snapshot_id: str, current: dict = Depends(require_perm("MANAGE_ARCHIVE"))):
    try:
        oid = ObjectId(snapshot_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    snap = await db.archive_snapshots.find_one({"_id": oid})
    if not snap:
        raise HTTPException(404, "Snapshot not found")
    snap_data = await build_snapshot_data(snap["user_id"], snap["year"], snap["month"])
    await db.archive_snapshots.update_one({"_id": oid}, {"$set": {
        "data": snap_data,
        "updated_at": now_iso(),
        "saved_by": str(current["_id"]),
        "saved_by_name": current.get("name", ""),
    }})
    snap = await db.archive_snapshots.find_one({"_id": oid})
    out = {**snap, "id": str(snap["_id"])}
    out.pop("_id", None)
    await ws_manager.broadcast({"type": "archive_updated", "data": out})
    return out

@api_router.get("/schedule/archive/snapshots")
async def list_snapshots(user_id: Optional[str] = None, current: dict = Depends(require_perm("VIEW_ARCHIVE"))):
    q = {}
    if user_id:
        q["user_id"] = user_id
    snaps = await db.archive_snapshots.find(q).sort([("year", -1), ("month", -1), ("version", -1)]).to_list(500)
    return [{
        "id": str(s["_id"]),
        "user_id": s["user_id"],
        "user_name": s.get("user_name"),
        "username": s.get("username"),
        "year": s["year"],
        "month": s["month"],
        "version": s.get("version", 1),
        "totals": s.get("data", {}).get("totals", {}),
        "saved_by_name": s.get("saved_by_name"),
        "created_at": s.get("created_at"),
        "updated_at": s.get("updated_at"),
    } for s in snaps]

@api_router.get("/schedule/archive/snapshots/{snapshot_id}")
async def get_snapshot(snapshot_id: str, _: dict = Depends(require_perm("VIEW_ARCHIVE"))):
    try:
        oid = ObjectId(snapshot_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    s = await db.archive_snapshots.find_one({"_id": oid})
    if not s:
        raise HTTPException(404, "Not found")
    return {**{k: v for k, v in s.items() if k != "_id"}, "id": str(s["_id"])}

@api_router.delete("/schedule/archive/snapshots/{snapshot_id}")
async def del_snapshot(snapshot_id: str, _: dict = Depends(require_perm("MANAGE_ARCHIVE"))):
    try:
        oid = ObjectId(snapshot_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    await db.archive_snapshots.delete_one({"_id": oid})
    return {"ok": True}

@api_router.get("/schedule/archive/snapshots/{snapshot_id}/pdf")
async def download_snapshot_pdf(snapshot_id: str, current: dict = Depends(require_perm("VIEW_ARCHIVE"))):
    try:
        oid = ObjectId(snapshot_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    s = await db.archive_snapshots.find_one({"_id": oid})
    if not s:
        raise HTTPException(404, "Not found")
    pdf_bytes = build_pdf(s)
    fname = f"archive_{s.get('username','user')}_{s['year']}_{s['month']:02d}_v{s.get('version',1)}.pdf"
    return StreamingResponse(io.BytesIO(pdf_bytes), media_type="application/pdf", headers={
        "Content-Disposition": f"attachment; filename={fname}",
    })

def build_pdf(snap: dict) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    y = h - 2*cm
    c.setFont("Helvetica-Bold", 18)
    c.drawString(2*cm, y, f"Schedule Archive — {snap.get('user_name', '')}")
    y -= 0.7*cm
    c.setFont("Helvetica", 11)
    c.drawString(2*cm, y, f"Username: {snap.get('username','')}    Period: {snap['year']}-{snap['month']:02d}    Version: {snap.get('version',1)}")
    y -= 0.6*cm
    totals = snap.get("data", {}).get("totals", {})
    total_min = totals.get("total_minutes", 0)
    total_h = total_min // 60
    total_m = total_min % 60
    c.drawString(2*cm, y, f"Total Hours: {total_h}h {total_m:02d}m   Days Worked: {totals.get('days_worked',0)}   Days Off: {totals.get('days_off',0)}")
    y -= 0.5*cm
    c.line(2*cm, y, w-2*cm, y)
    y -= 0.6*cm
    c.setFont("Helvetica-Bold", 11)
    c.drawString(2*cm, y, "Date")
    c.drawString(5*cm, y, "Status")
    c.drawString(8*cm, y, "Shift 1")
    c.drawString(12*cm, y, "Shift 2")
    c.drawString(16*cm, y, "Total")
    y -= 0.4*cm
    c.line(2*cm, y, w-2*cm, y)
    y -= 0.5*cm
    c.setFont("Helvetica", 10)

    days = snap.get("data", {}).get("days", [])
    hours = snap.get("data", {}).get("hours", [])
    by_date = {h["date"]: h for h in hours}
    status_by = {d["date"]: d["status"] for d in days}

    all_dates = sorted(set(list(status_by.keys()) + list(by_date.keys())))
    for date in all_dates:
        if y < 2*cm:
            c.showPage()
            y = h - 2*cm
            c.setFont("Helvetica", 10)
        st = status_by.get(date, "—")
        h_rec = by_date.get(date, {})
        s1 = f"{h_rec.get('shift1_start','—') or '—'} → {h_rec.get('shift1_end','—') or '—'}"
        s2 = f"{h_rec.get('shift2_start','—') or '—'} → {h_rec.get('shift2_end','—') or '—'}"
        day_min = calc_minutes(h_rec.get('shift1_start'), h_rec.get('shift1_end')) + calc_minutes(h_rec.get('shift2_start'), h_rec.get('shift2_end'))
        d_h, d_m = day_min // 60, day_min % 60
        if st == "working":
            c.setFillColor(colors.green)
        elif st == "off":
            c.setFillColor(colors.red)
        else:
            c.setFillColor(colors.grey)
        c.drawString(2*cm, y, date)
        c.drawString(5*cm, y, st)
        c.setFillColor(colors.black)
        c.drawString(8*cm, y, s1)
        c.drawString(12*cm, y, s2)
        c.drawString(16*cm, y, f"{d_h}h {d_m:02d}m")
        y -= 0.5*cm

    c.showPage()
    c.save()
    return buf.getvalue()

# ---------------- Inventory ----------------
@api_router.get("/inventory")
async def list_inventory(channel_id: Optional[str] = None, _: dict = Depends(require_perm("VIEW_INVENTORY"))):
    q = {}
    if channel_id:
        q["channel_id"] = channel_id
    items = await db.inventory.find(q).sort("created_at", -1).to_list(2000)
    return [{
        "id": str(i["_id"]),
        "channel_id": i.get("channel_id"),
        "name": i["name"],
        "image_url": i.get("image_url"),
        "quantity": i.get("quantity"),
        "status": i.get("status", "in_stock"),
        "notes": i.get("notes"),
    } for i in items]

@api_router.post("/inventory")
async def create_item(payload: InventoryItemIn, _: dict = Depends(require_perm("MANAGE_INVENTORY"))):
    doc = {**payload.model_dump(), "created_at": now_iso()}
    res = await db.inventory.insert_one(doc)
    i = await db.inventory.find_one({"_id": res.inserted_id})
    return {"id": str(i["_id"]), **{k: v for k, v in i.items() if k != "_id"}}

@api_router.put("/inventory/{item_id}")
async def update_item(item_id: str, payload: InventoryItemIn, _: dict = Depends(require_perm("MANAGE_INVENTORY"))):
    try:
        oid = ObjectId(item_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    await db.inventory.update_one({"_id": oid}, {"$set": payload.model_dump()})
    i = await db.inventory.find_one({"_id": oid})
    if not i:
        raise HTTPException(404, "Not found")
    return {"id": str(i["_id"]), **{k: v for k, v in i.items() if k != "_id"}}

@api_router.delete("/inventory/{item_id}")
async def delete_item(item_id: str, _: dict = Depends(require_perm("MANAGE_INVENTORY"))):
    try:
        oid = ObjectId(item_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    await db.inventory.delete_one({"_id": oid})
    return {"ok": True}

@api_router.post("/inventory/bulk-notify-empty")
async def bulk_notify(payload: BulkNotifyIn, current: dict = Depends(require_perm("REQUEST_RESTOCK"))):
    if not payload.item_ids:
        raise HTTPException(400, "No items selected")
    oids = []
    for iid in payload.item_ids:
        try: oids.append(ObjectId(iid))
        except Exception: pass
    items = await db.inventory.find({"_id": {"$in": oids}}).to_list(500)
    if not items:
        raise HTTPException(404, "No items found")
    # Mark them out
    await db.inventory.update_many({"_id": {"$in": oids}}, {"$set": {"status": "out"}})
    items_data = [{"id": str(i["_id"]), "name": i["name"], "channel_id": i.get("channel_id")} for i in items]
    channel_name = ""
    if payload.channel_id:
        ch = await get_channel(payload.channel_id)
        if ch: channel_name = ch.get("name", "")
    notif = {
        "type": "inventory_bulk_out",
        "title": f"Restock — {len(items_data)} item(s)",
        "items": items_data,
        "channel_id": payload.channel_id,
        "channel_name": channel_name,
        "message": payload.message or "",
        "from_user_id": str(current["_id"]),
        "from_user_name": current.get("name", ""),
        "read_by": [],
        "created_at": now_iso(),
    }
    res = await db.notifications.insert_one(notif)
    notif["id"] = str(res.inserted_id)
    notif.pop("_id", None)
    await ws_manager.broadcast({"type": "notification", "data": notif})
    return notif

# ---------------- Uploads ----------------
@api_router.post("/upload/image")
async def upload_image(file: UploadFile = File(...), _: dict = Depends(get_current_user)):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(400, "Not an image")
    ext = (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else "png"
    ext = "".join(c for c in ext if c.isalnum())[:5] or "png"
    fname = f"{uuid.uuid4().hex}.{ext}"
    dest = UPLOAD_DIR / "images" / fname
    with dest.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)
    return {"url": f"/api/uploads/images/{fname}"}

@api_router.post("/upload/avatar")
async def upload_avatar(file: UploadFile = File(...), current: dict = Depends(get_current_user)):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(400, "Not an image")
    ext = (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else "png"
    ext = "".join(c for c in ext if c.isalnum())[:5] or "png"
    fname = f"{uuid.uuid4().hex}.{ext}"
    dest = UPLOAD_DIR / "avatars" / fname
    with dest.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)
    url = f"/api/uploads/avatars/{fname}"
    await db.users.update_one({"_id": current["_id"]}, {"$set": {"avatar_url": url}})
    return {"url": url}

@api_router.post("/upload/voice")
async def upload_voice(file: UploadFile = File(...), _: dict = Depends(require_perm("SEND_VOICE"))):
    ext = (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else "webm"
    ext = "".join(c for c in ext if c.isalnum())[:5] or "webm"
    fname = f"{uuid.uuid4().hex}.{ext}"
    dest = UPLOAD_DIR / "voice" / fname
    with dest.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)
    return {"url": f"/api/uploads/voice/{fname}"}

# ---------------- Chat ----------------
@api_router.get("/chat/messages")
async def list_messages(limit: int = 100, _: dict = Depends(require_perm("VIEW_CHAT"))):
    msgs = await db.messages.find({}).sort("created_at", -1).limit(min(limit, 500)).to_list(500)
    msgs.reverse()
    return [{
        "id": str(m["_id"]),
        "user_id": m.get("user_id"),
        "user_name": m.get("user_name"),
        "type": m.get("type", "text"),
        "content": m.get("content"),
        "attachment_url": m.get("attachment_url"),
        "duration": m.get("duration"),
        "created_at": m.get("created_at"),
    } for m in msgs]

async def _post_message(current: dict, type_: str, content: Optional[str], attachment_url: Optional[str], duration: Optional[float] = None):
    doc = {
        "user_id": str(current["_id"]),
        "user_name": current.get("name", ""),
        "type": type_,
        "content": content,
        "attachment_url": attachment_url,
        "duration": duration,
        "created_at": now_iso(),
    }
    res = await db.messages.insert_one(doc)
    out = {"id": str(res.inserted_id), **{k: v for k, v in doc.items() if k != "_id"}}
    await ws_manager.broadcast({"type": "message", "data": out})
    return out

@api_router.post("/chat/messages")
async def send_text(payload: ChatTextIn, current: dict = Depends(require_perm("SEND_MESSAGES"))):
    return await _post_message(current, "text", payload.content.strip(), None)

@api_router.post("/chat/messages/image")
async def send_image(file: UploadFile = File(...), current: dict = Depends(require_perm("SEND_IMAGES"))):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(400, "Not an image")
    ext = (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else "png"
    ext = "".join(c for c in ext if c.isalnum())[:5] or "png"
    fname = f"{uuid.uuid4().hex}.{ext}"
    dest = UPLOAD_DIR / "images" / fname
    with dest.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)
    url = f"/api/uploads/images/{fname}"
    return await _post_message(current, "image", None, url)

@api_router.post("/chat/messages/voice")
async def send_voice(file: UploadFile = File(...), duration: float = Form(0.0), current: dict = Depends(require_perm("SEND_VOICE"))):
    ext = (file.filename or "").rsplit(".", 1)[-1].lower() if "." in (file.filename or "") else "webm"
    ext = "".join(c for c in ext if c.isalnum())[:5] or "webm"
    fname = f"{uuid.uuid4().hex}.{ext}"
    dest = UPLOAD_DIR / "voice" / fname
    with dest.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)
    url = f"/api/uploads/voice/{fname}"
    return await _post_message(current, "voice", None, url, duration)

@api_router.delete("/chat/messages/{msg_id}")
async def delete_message(msg_id: str, current: dict = Depends(get_current_user)):
    perms = await collect_user_perms(current)
    try:
        oid = ObjectId(msg_id)
    except Exception:
        raise HTTPException(400, "Invalid id")
    msg = await db.messages.find_one({"_id": oid})
    if not msg:
        raise HTTPException(404, "Not found")
    is_self = msg.get("user_id") == str(current["_id"])
    if not (is_self or "DELETE_MESSAGES" in perms):
        raise HTTPException(403, "Forbidden")
    await db.messages.delete_one({"_id": oid})
    await ws_manager.broadcast({"type": "message_deleted", "data": {"id": msg_id}})
    return {"ok": True}

# ---------------- Notifications ----------------
@api_router.get("/notifications")
async def list_notifications(current: dict = Depends(require_perm("VIEW_NOTIFICATIONS"))):
    ns = await db.notifications.find({}).sort("created_at", -1).to_list(500)
    me_id = str(current["_id"])
    return [{
        "id": str(n["_id"]),
        "type": n.get("type"),
        "title": n.get("title"),
        "message": n.get("message"),
        "items": n.get("items"),
        "item_id": n.get("item_id"),
        "item_name": n.get("item_name"),
        "channel_id": n.get("channel_id"),
        "channel_name": n.get("channel_name"),
        "from_user_id": n.get("from_user_id"),
        "from_user_name": n.get("from_user_name"),
        "target_user_id": n.get("target_user_id"),
        "target_date": n.get("target_date"),
        "read": me_id in (n.get("read_by", []) or []),
        "created_at": n.get("created_at"),
    } for n in ns]

@api_router.get("/notifications/unread-count")
async def unread_count(current: dict = Depends(get_current_user)):
    perms = await collect_user_perms(current)
    if "VIEW_NOTIFICATIONS" not in perms:
        return {"count": 0}
    me_id = str(current["_id"])
    count = await db.notifications.count_documents({"read_by": {"$ne": me_id}})
    return {"count": count}

@api_router.post("/notifications/{nid}/read")
async def read_notification(nid: str, current: dict = Depends(require_perm("VIEW_NOTIFICATIONS"))):
    try:
        oid = ObjectId(nid)
    except Exception:
        raise HTTPException(400, "Invalid id")
    me_id = str(current["_id"])
    await db.notifications.update_one({"_id": oid}, {"$addToSet": {"read_by": me_id}})
    return {"ok": True}

@api_router.post("/notifications/read-all")
async def read_all_notifications(current: dict = Depends(require_perm("VIEW_NOTIFICATIONS"))):
    me_id = str(current["_id"])
    await db.notifications.update_many({}, {"$addToSet": {"read_by": me_id}})
    return {"ok": True}

@api_router.delete("/notifications/{nid}")
async def delete_notification(nid: str, _: dict = Depends(require_perm("MANAGE_NOTIFICATIONS"))):
    try:
        oid = ObjectId(nid)
    except Exception:
        raise HTTPException(400, "Invalid id")
    await db.notifications.delete_one({"_id": oid})
    return {"ok": True}

# ---------------- WebSocket ----------------
@app.websocket("/api/ws")
async def websocket_endpoint(websocket: WebSocket):
    token = websocket.query_params.get("token")
    if not token:
        await websocket.close(code=4401)
        return
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
        user = await db.users.find_one({"_id": ObjectId(payload["sub"])})
        if not user:
            await websocket.close(code=4401)
            return
    except Exception:
        await websocket.close(code=4401)
        return
    await ws_manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)

# ---------------- Health ----------------
@api_router.get("/")
async def root():
    return {"message": "Workspace API v2", "permissions": PERMISSIONS}

# ---------------- Startup ----------------
@app.on_event("startup")
async def startup():
    # Drop legacy unique indexes from v1
    try:
        existing_indexes = await db.users.index_information()
        if "email_1" in existing_indexes:
            await db.users.drop_index("email_1")
    except Exception:
        pass
    try:
        ds_indexes = await db.day_status.index_information()
        # v1 had global unique on date — drop in favor of per-user compound
        if "date_1" in ds_indexes:
            await db.day_status.drop_index("date_1")
    except Exception:
        pass
    await db.users.create_index("username", unique=True, sparse=True)
    await db.day_status.create_index([("user_id", 1), ("date", 1)], unique=True)
    await db.work_hours.create_index([("user_id", 1), ("date", 1)], unique=True)
    await db.messages.create_index("created_at")
    await db.notifications.create_index("created_at")
    await db.archive_snapshots.create_index([("user_id", 1), ("year", 1), ("month", 1), ("version", -1)])
    await db.inventory.create_index("channel_id")
    await db.channels.create_index("position")

    # Seed default Employee role
    default_role = await db.roles.find_one({"is_default": True})
    if not default_role:
        await db.roles.insert_one({
            "name": "Employee",
            "color": "#10B981",
            "position": 0,
            "permissions": DEFAULT_EMPLOYEE_PERMISSIONS,
            "is_default": True,
            "created_at": now_iso(),
        })
    else:
        # Ensure default has VIEW_ARCHIVE
        if "VIEW_ARCHIVE" not in default_role.get("permissions", []):
            await db.roles.update_one({"_id": default_role["_id"]}, {"$addToSet": {"permissions": "VIEW_ARCHIVE"}})

    # Seed default channels (one per type, plus 2 inventories)
    seed_channels = [
        {"key": "schedule",       "name": "schedule",       "type": "schedule",      "position": 1, "icon": "calendar"},
        {"key": "archive",        "name": "archive",        "type": "archive",       "position": 2, "icon": "archive"},
        {"key": "inventory_main", "name": "inventory_main", "type": "inventory",     "position": 3, "icon": "boxes"},
        {"key": "inventory_alt",  "name": "inventory_alt",  "type": "inventory",     "position": 4, "icon": "boxes"},
        {"key": "chat",           "name": "chat",           "type": "chat",          "position": 5, "icon": "message"},
        {"key": "notifications",  "name": "notifications",  "type": "notifications", "position": 6, "icon": "bell"},
        {"key": "members",        "name": "members",        "type": "members",       "position": 7, "icon": "users"},
        {"key": "roles",          "name": "roles",          "type": "roles",         "position": 8, "icon": "shield"},
    ]
    for sc in seed_channels:
        existing = await db.channels.find_one({"key": sc["key"]})
        if not existing:
            await db.channels.insert_one({**sc, "is_default": True, "created_at": now_iso()})

    # Seed owner with username
    owner_username = (os.environ.get("OWNER_USERNAME") or "owner").lower()
    owner_password = os.environ.get("OWNER_PASSWORD", "owner123")
    owner_name = os.environ.get("OWNER_NAME", "Owner")
    existing_owner = await db.users.find_one({"$or": [{"username": owner_username}, {"is_owner": True}]})
    if not existing_owner:
        await db.users.insert_one({
            "username": owner_username,
            "password_hash": hash_password(owner_password),
            "name": owner_name,
            "is_owner": True,
            "is_active": True,
            "role_ids": [],
            "avatar_url": None,
            "created_at": now_iso(),
        })
    else:
        update = {}
        if not existing_owner.get("username"):
            update["username"] = owner_username
        if "is_active" not in existing_owner:
            update["is_active"] = True
        if not existing_owner.get("is_owner"):
            update["is_owner"] = True
        if update:
            await db.users.update_one({"_id": existing_owner["_id"]}, {"$set": update})

    # Migrate existing users without username (use email prefix)
    async for u in db.users.find({"username": {"$exists": False}}):
        em = (u.get("email") or "").split("@")[0].lower() or f"user{str(u['_id'])[:6]}"
        candidate = em
        i = 1
        while await db.users.find_one({"username": candidate, "_id": {"$ne": u["_id"]}}):
            i += 1
            candidate = f"{em}{i}"
        await db.users.update_one({"_id": u["_id"]}, {"$set": {"username": candidate, "is_active": True}})

    # Strip the legacy `email` field from all users (no longer used; was source of dup-key errors)
    await db.users.update_many({"email": {"$exists": True}}, {"$unset": {"email": ""}})

@app.on_event("shutdown")
async def shutdown_db_client():
    client.close()

app.include_router(api_router)

app.add_middleware(
    CORSMiddleware,
    allow_credentials=False,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

logging.basicConfig(level=logging.INFO)
