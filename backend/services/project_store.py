"""
Project Store – InfraProfile AI Phase 5
SQLite-based project management with user auth, versioning, and sharing.

Tables: users, projects, versions, shares
"""

import os, json, hashlib, secrets, time
from typing import Optional, List, Dict, Any
from datetime import datetime, timedelta
import aiosqlite

DB_PATH = os.environ.get("INFRAPROFILE_DB", "/tmp/infraprofile.db")


# ══════════════════════════════════════════════════════════════════════════════
# DATABASE INIT
# ══════════════════════════════════════════════════════════════════════════════

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,
    username    TEXT UNIQUE NOT NULL,
    email       TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    full_name   TEXT DEFAULT '',
    role        TEXT DEFAULT 'engineer',
    created_at  TEXT NOT NULL,
    last_login  TEXT
);

CREATE TABLE IF NOT EXISTS projects (
    id          TEXT PRIMARY KEY,
    owner_id    TEXT NOT NULL,
    name        TEXT NOT NULL,
    description TEXT DEFAULT '',
    project_type TEXT DEFAULT 'drainage',
    template_name TEXT DEFAULT 'drainage_standard',
    status      TEXT DEFAULT 'active',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    tags        TEXT DEFAULT '[]',
    FOREIGN KEY(owner_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS versions (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL,
    version_no  INTEGER NOT NULL,
    label       TEXT DEFAULT '',
    author_id   TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    profile_json TEXT NOT NULL,
    settings_json TEXT DEFAULT '{}',
    stats_json  TEXT DEFAULT '{}',
    change_summary TEXT DEFAULT '',
    FOREIGN KEY(project_id) REFERENCES projects(id),
    FOREIGN KEY(author_id)  REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS shares (
    id          TEXT PRIMARY KEY,
    project_id  TEXT NOT NULL,
    shared_with_id TEXT,
    share_token TEXT UNIQUE,
    permission  TEXT DEFAULT 'view',
    expires_at  TEXT,
    created_at  TEXT NOT NULL,
    FOREIGN KEY(project_id) REFERENCES projects(id)
);

CREATE TABLE IF NOT EXISTS sessions (
    token       TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS snapshot_shares (
    token       TEXT PRIMARY KEY,
    title       TEXT DEFAULT '',
    profile_json TEXT NOT NULL,
    settings_json TEXT DEFAULT '{}',
    meta_json   TEXT DEFAULT '{}',
    created_at  TEXT NOT NULL,
    expires_at  TEXT,
    view_count  INTEGER DEFAULT 0
);
"""


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        await db.commit()
        # Seed default admin
        admin_exists = await db.execute("SELECT id FROM users WHERE username='admin'")
        row = await admin_exists.fetchone()
        if not row:
            await db.execute(
                "INSERT INTO users(id,username,email,password_hash,full_name,role,created_at) VALUES(?,?,?,?,?,?,?)",
                (_uid(), "admin", "admin@infraprofile.ai",
                 _hash_password("admin123"), "Administrator", "admin", _now())
            )
            await db.commit()


# ══════════════════════════════════════════════════════════════════════════════
# AUTH
# ══════════════════════════════════════════════════════════════════════════════

async def register_user(username: str, email: str, password: str,
                         full_name: str = "", role: str = "engineer") -> Dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        # Check duplicates
        cur = await db.execute("SELECT id FROM users WHERE username=? OR email=?", (username, email))
        if await cur.fetchone():
            raise ValueError("Username hoặc email đã tồn tại")
        uid = _uid()
        await db.execute(
            "INSERT INTO users(id,username,email,password_hash,full_name,role,created_at) VALUES(?,?,?,?,?,?,?)",
            (uid, username, email, _hash_password(password), full_name, role, _now())
        )
        await db.commit()
        return {"id": uid, "username": username, "email": email,
                "full_name": full_name, "role": role}


async def login(username: str, password: str) -> Dict:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM users WHERE username=? OR email=?", (username, username))
        user = await cur.fetchone()
        if not user or not _verify_password(password, user["password_hash"]):
            raise ValueError("Sai tên đăng nhập hoặc mật khẩu")

        token = secrets.token_urlsafe(32)
        expires = (datetime.utcnow() + timedelta(days=30)).isoformat()
        await db.execute(
            "INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)",
            (token, user["id"], _now(), expires))
        await db.execute(
            "UPDATE users SET last_login=? WHERE id=?", (_now(), user["id"]))
        await db.commit()

        return {
            "token":  token,
            "user":   {"id":user["id"],"username":user["username"],
                        "email":user["email"],"full_name":user["full_name"],"role":user["role"]},
            "expires": expires
        }


async def verify_token(token: str) -> Optional[Dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """SELECT u.id,u.username,u.email,u.full_name,u.role,s.expires_at
               FROM sessions s JOIN users u ON s.user_id=u.id
               WHERE s.token=?""", (token,))
        row = await cur.fetchone()
        if not row:
            return None
        if row["expires_at"] < _now():
            await db.execute("DELETE FROM sessions WHERE token=?", (token,))
            await db.commit()
            return None
        return dict(row)


async def logout(token: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM sessions WHERE token=?", (token,))
        await db.commit()


# ══════════════════════════════════════════════════════════════════════════════
# PROJECTS
# ══════════════════════════════════════════════════════════════════════════════

async def create_project(owner_id: str, name: str,
                          description: str = "",
                          project_type: str = "drainage",
                          template_name: str = "drainage_standard",
                          tags: List[str] = None) -> Dict:
    async with aiosqlite.connect(DB_PATH) as db:
        pid = _uid()
        now = _now()
        await db.execute(
            """INSERT INTO projects(id,owner_id,name,description,project_type,
               template_name,status,created_at,updated_at,tags)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (pid, owner_id, name, description, project_type,
             template_name, "active", now, now, json.dumps(tags or []))
        )
        await db.commit()
        return {"id":pid,"name":name,"owner_id":owner_id,"status":"active",
                "created_at":now,"version_count":0}


async def list_projects(user_id: str, include_shared: bool = True) -> List[Dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        rows = await db.execute_fetchall(
            """SELECT p.*,
               (SELECT COUNT(*) FROM versions v WHERE v.project_id=p.id) as version_count,
               (SELECT MAX(v.created_at) FROM versions v WHERE v.project_id=p.id) as last_version
               FROM projects p
               WHERE p.owner_id=? AND p.status='active'
               ORDER BY p.updated_at DESC""", (user_id,))
        projects = [dict(r) for r in rows]
        # Parse JSON tags
        for p in projects:
            p["tags"] = json.loads(p.get("tags","[]") or "[]")
        if include_shared:
            shared = await db.execute_fetchall(
                """SELECT p.*,
                   (SELECT COUNT(*) FROM versions v WHERE v.project_id=p.id) as version_count,
                   s.permission
                   FROM shares s JOIN projects p ON s.project_id=p.id
                   WHERE s.shared_with_id=? AND p.status='active'""", (user_id,))
            for r in shared:
                d = dict(r)
                d["tags"] = json.loads(d.get("tags","[]") or "[]")
                d["_shared"] = True
                projects.append(d)
        return projects


async def get_project(project_id: str, user_id: str = None) -> Optional[Dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """SELECT p.*,
               (SELECT COUNT(*) FROM versions v WHERE v.project_id=p.id) as version_count
               FROM projects p WHERE p.id=?""", (project_id,))
        row = await cur.fetchone()
        if not row:
            return None
        p = dict(row)
        p["tags"] = json.loads(p.get("tags","[]") or "[]")
        return p


async def update_project(project_id: str, updates: Dict) -> bool:
    allowed = {"name","description","template_name","tags","status"}
    safe = {k:v for k,v in updates.items() if k in allowed}
    if not safe:
        return False
    if "tags" in safe:
        safe["tags"] = json.dumps(safe["tags"])
    safe["updated_at"] = _now()
    fields = ", ".join(f"{k}=?" for k in safe)
    vals = list(safe.values()) + [project_id]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE projects SET {fields} WHERE id=?", vals)
        await db.commit()
    return True


async def delete_project(project_id: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE projects SET status='deleted' WHERE id=?", (project_id,))
        await db.commit()


# ══════════════════════════════════════════════════════════════════════════════
# VERSIONS (git-style history)
# ══════════════════════════════════════════════════════════════════════════════

async def save_version(project_id: str, author_id: str,
                        profile: Dict, settings: Dict,
                        label: str = "", change_summary: str = "") -> Dict:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT MAX(version_no) as mx FROM versions WHERE project_id=?", (project_id,))
        row = await cur.fetchone()
        next_ver = (row[0] or 0) + 1

        vid = _uid()
        stats = profile.get("stats", {})
        await db.execute(
            """INSERT INTO versions(id,project_id,version_no,label,author_id,created_at,
               profile_json,settings_json,stats_json,change_summary)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (vid, project_id, next_ver, label or f"v{next_ver}",
             author_id, _now(),
             json.dumps(profile), json.dumps(settings), json.dumps(stats),
             change_summary)
        )
        await db.execute("UPDATE projects SET updated_at=? WHERE id=?", (_now(), project_id))
        await db.commit()
        return {"id":vid,"version_no":next_ver,"label":label or f"v{next_ver}",
                "stats":stats,"created_at":_now()}


async def list_versions(project_id: str) -> List[Dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        rows = await db.execute_fetchall(
            """SELECT v.id,v.version_no,v.label,v.author_id,v.created_at,
               v.stats_json,v.change_summary,u.username as author_name
               FROM versions v LEFT JOIN users u ON v.author_id=u.id
               WHERE v.project_id=?
               ORDER BY v.version_no DESC""", (project_id,))
        result = []
        for r in rows:
            d = dict(r)
            d["stats"] = json.loads(d.pop("stats_json","{}") or "{}")
            result.append(d)
        return result


async def get_version(version_id: str) -> Optional[Dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM versions WHERE id=?", (version_id,))
        row = await cur.fetchone()
        if not row:
            return None
        d = dict(row)
        d["profile"]  = json.loads(d.pop("profile_json","{}"))
        d["settings"] = json.loads(d.pop("settings_json","{}"))
        d["stats"]    = json.loads(d.pop("stats_json","{}"))
        return d


async def diff_versions(ver_id_a: str, ver_id_b: str) -> Dict:
    """Compare two versions and return a diff summary."""
    va = await get_version(ver_id_a)
    vb = await get_version(ver_id_b)
    if not va or not vb:
        raise ValueError("Version không tìm thấy")

    sa, sb = va.get("stats",{}), vb.get("stats",{})
    diff = {}
    for k in set(list(sa.keys()) + list(sb.keys())):
        va_val = sa.get(k)
        vb_val = sb.get(k)
        if va_val != vb_val:
            diff[k] = {"from": va_val, "to": vb_val,
                        "delta": (vb_val - va_val) if isinstance(va_val, (int,float)) and isinstance(vb_val,(int,float)) else None}

    # Point-level changes
    pts_a = va.get("profile",{}).get("points",[])
    pts_b = vb.get("profile",{}).get("points",[])
    changed_pts = []
    pt_map_a = {round(p["station"],2): p for p in pts_a}
    pt_map_b = {round(p["station"],2): p for p in pts_b}
    for st, pb in pt_map_b.items():
        pa = pt_map_a.get(st)
        if pa and pa.get("design_elev") != pb.get("design_elev"):
            changed_pts.append({
                "station": pb["station_label"],
                "design_from": pa.get("design_elev"),
                "design_to":   pb.get("design_elev"),
                "delta": round((pb.get("design_elev") or 0) - (pa.get("design_elev") or 0), 3)
            })

    return {
        "version_a": {"id":ver_id_a,"no":va.get("version_no"),"label":va.get("label")},
        "version_b": {"id":ver_id_b,"no":vb.get("version_no"),"label":vb.get("label")},
        "stats_diff": diff,
        "changed_points": changed_pts[:50],
        "summary": f"{len(changed_pts)} điểm thay đổi, "
                   f"{diff.get('total_length',{}).get('delta',0) or 0:.1f}m chiều dài thay đổi",
    }


# ══════════════════════════════════════════════════════════════════════════════
# SHARING
# ══════════════════════════════════════════════════════════════════════════════

async def share_project(project_id: str, shared_with_id: str = None,
                         permission: str = "view",
                         days_valid: int = 30) -> Dict:
    sid = _uid()
    token = secrets.token_urlsafe(16)
    expires = (datetime.utcnow() + timedelta(days=days_valid)).isoformat()
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT INTO shares(id,project_id,shared_with_id,share_token,permission,expires_at,created_at) VALUES(?,?,?,?,?,?,?)",
            (sid, project_id, shared_with_id, token, permission, expires, _now()))
        await db.commit()
    return {"share_id":sid, "token":token, "permission":permission, "expires":expires}


async def get_project_by_share_token(token: str) -> Optional[Dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """SELECT p.*, s.permission FROM shares s JOIN projects p ON s.project_id=p.id
               WHERE s.share_token=? AND (s.expires_at IS NULL OR s.expires_at > ?)""",
            (token, _now()))
        row = await cur.fetchone()
        return dict(row) if row else None


# ── SNAPSHOT SHARES (public, no auth) ────────────────────────────────────────

async def create_snapshot_share(profile: dict, settings: dict = None,
                                 title: str = "", days_valid: int = 30,
                                 meta: dict = None) -> dict:
    """Create a public read-only share link for a profile snapshot."""
    token = secrets.token_urlsafe(18)
    expires = (datetime.utcnow() + timedelta(days=days_valid)).isoformat() if days_valid > 0 else None
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """INSERT INTO snapshot_shares(token,title,profile_json,settings_json,meta_json,created_at,expires_at)
               VALUES(?,?,?,?,?,?,?)""",
            (token, title or "Trắc dọc",
             json.dumps(profile, ensure_ascii=False),
             json.dumps(settings or {}, ensure_ascii=False),
             json.dumps(meta or {}, ensure_ascii=False),
             _now(), expires)
        )
        await db.commit()
    return {"token": token, "expires_at": expires, "title": title}


async def get_snapshot_share(token: str) -> Optional[dict]:
    """Fetch a public shared profile snapshot. Increments view_count."""
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """SELECT * FROM snapshot_shares
               WHERE token=? AND (expires_at IS NULL OR expires_at > ?)""",
            (token, _now()))
        row = await cur.fetchone()
        if not row:
            return None
        await db.execute("UPDATE snapshot_shares SET view_count=view_count+1 WHERE token=?", (token,))
        await db.commit()
        return {
            "token": row["token"],
            "title": row["title"],
            "profile": json.loads(row["profile_json"]),
            "settings": json.loads(row["settings_json"] or "{}"),
            "meta": json.loads(row["meta_json"] or "{}"),
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "view_count": row["view_count"] + 1,
        }


async def delete_snapshot_share(token: str) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("DELETE FROM snapshot_shares WHERE token=?", (token,))
        await db.commit()
        return cur.rowcount > 0


# ── UTILS ────────────────────────────────────────────────────────────────────

def _uid() -> str:
    return secrets.token_hex(12)

def _now() -> str:
    return datetime.utcnow().isoformat()

def _hash_password(pwd: str) -> str:
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt.encode(), 260000)
    return f"pbkdf2:{salt}:{h.hex()}"

def _verify_password(pwd: str, stored: str) -> bool:
    try:
        _, salt, stored_hash = stored.split(":")
        h = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt.encode(), 260000)
        return h.hex() == stored_hash
    except:
        return False
