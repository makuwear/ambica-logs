import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT_DIR = Path(__file__).resolve().parent
STATIC_DIR = ROOT_DIR / "static"
DATA_DIR = Path(os.environ.get("DATA_DIR", str(ROOT_DIR)))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "ambica_logs.db"
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
USE_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))
IST = timezone(timedelta(hours=5, minutes=30))
SESSION_COOKIE = "ambica_logs_session"
SESSION_DAYS = 7

ROLES = ("owner", "entry", "pending")


class _DBConn:
    """Unified thin wrapper over sqlite3 and psycopg2 so queries work identically."""

    def __init__(self) -> None:
        if USE_POSTGRES:
            import psycopg2
            import psycopg2.extras

            self._pg = True
            self._conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
        else:
            self._pg = False
            self._conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")

    def _sql(self, query: str) -> str:
        return query.replace("?", "%s") if self._pg else query

    def execute(self, query: str, params: tuple | list = ()):
        cur = self._conn.cursor()
        cur.execute(self._sql(query), tuple(params))
        return cur

    def commit(self) -> None:
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()


def get_conn() -> _DBConn:
    return _DBConn()


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, expected_hex = stored.split("$", 1)
    except ValueError:
        return False
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt.encode("utf-8"), n=16384, r=8, p=1)
    return hmac.compare_digest(dk.hex(), expected_hex)


def init_db() -> None:
    conn = get_conn()
    try:
        statements = [
            """
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at TEXT NOT NULL
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS entries (
                id TEXT PRIMARY KEY,
                item_name TEXT NOT NULL,
                party_name TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'Pure Silver',
                pieces INTEGER NOT NULL DEFAULT 1,
                gross_weight DOUBLE PRECISION NOT NULL,
                less_weight DOUBLE PRECISION NOT NULL DEFAULT 0,
                net_weight DOUBLE PRECISION NOT NULL,
                labour DOUBLE PRECISION NOT NULL DEFAULT 0,
                amount DOUBLE PRECISION NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                user_id TEXT NOT NULL,
                entered_by TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_entries_created_at ON entries(created_at DESC)",
        ]
        for stmt in statements:
            conn.execute(stmt)
        # Seed default owner & entry user if no users exist
        row = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
        count = row["cnt"] if isinstance(row, dict) else row[0]
        if count == 0:
            now = datetime.now(timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO users (id, username, name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), "naman@ambicalogs.vercel", "Owner (Admin)", hash_password("Naman#4321"), "owner", now),
            )
            conn.execute(
                "INSERT INTO users (id, username, name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), "staff1", "Staff User 1", hash_password("staff123"), "entry", now),
            )
        conn.commit()
    finally:
        conn.close()


def parse_float(val, field: str, allow_zero: bool = True, default: float = 0.0) -> float:
    if val is None or str(val).strip() == "":
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a valid number")
    if num < 0 or (not allow_zero and num <= 0):
        op = "greater than 0" if not allow_zero else "0 or greater"
        raise ValueError(f"{field} must be {op}")
    return num


def parse_int(val, field: str, default: int = 1) -> int:
    if val is None or str(val).strip() == "":
        return default
    try:
        num = int(float(val))
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a whole number")
    if num < 0:
        raise ValueError(f"{field} must be 0 or greater")
    return num


def compute_entry_fields(data: dict) -> dict:
    item_name = str(data.get("item_name", "")).strip()
    if not item_name:
        raise ValueError("Item name is required")
    party_name = str(data.get("party_name", "")).strip()
    category = str(data.get("category", "Pure Silver")).strip() or "Pure Silver"
    pieces = parse_int(data.get("pieces"), "Pieces", default=1)
    gross_weight = parse_float(data.get("gross_weight"), "Gross weight", allow_zero=False)
    less_weight = parse_float(data.get("less_weight"), "Less weight", allow_zero=True, default=0.0)
    if less_weight > gross_weight:
        raise ValueError("Less weight cannot be greater than gross weight")
    net_weight = round(gross_weight - less_weight, 3)
    labour = parse_float(data.get("labour"), "Labour", allow_zero=True, default=0.0)
    amount = round(net_weight * labour, 2)
    notes = str(data.get("notes", "")).strip()
    return {
        "item_name": item_name[:200],
        "party_name": party_name[:120],
        "category": category[:60],
        "pieces": pieces,
        "gross_weight": round(gross_weight, 3),
        "less_weight": round(less_weight, 3),
        "net_weight": net_weight,
        "labour": round(labour, 2),
        "amount": amount,
        "notes": notes[:500],
    }


def ist_day_start_utc(day: str) -> datetime:
    d = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=IST)
    return d.astimezone(timezone.utc)


def build_entry_filter(params: dict) -> tuple[str, list]:
    clauses = []
    args = []
    date_from = (params.get("date_from") or [""])[0].strip()
    date_to = (params.get("date_to") or [""])[0].strip()
    search = (params.get("q") or [""])[0].strip()

    if date_from:
        clauses.append("created_at >= ?")
        args.append(ist_day_start_utc(date_from).isoformat())
    if date_to:
        clauses.append("created_at < ?")
        args.append((ist_day_start_utc(date_to) + timedelta(days=1)).isoformat())
    if search:
        like = f"%{search}%"
        clauses.append("(item_name LIKE ? OR party_name LIKE ? OR category LIKE ? OR entered_by LIKE ? OR notes LIKE ?)")
        args.extend([like, like, like, like, like])

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, args


class WTLogHandler(BaseHTTPRequestHandler):
    server_version = "AmbicaLogs/1.0"

    def log_message(self, format: str, *args) -> None:
        # Keep console output concise
        pass

    def _send_json(self, status: int, payload: dict | list, headers: dict | None = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _send_bytes(self, status: int, content_type: str, data: bytes, extra_headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0 or length > 1_000_000:
            raise ValueError("Invalid request body")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _current_user(self) -> dict | None:
        cookie_header = self.headers.get("Cookie", "")
        if not cookie_header:
            return None
        cookie = SimpleCookie()
        cookie.load(cookie_header)
        morsel = cookie.get(SESSION_COOKIE)
        if not morsel:
            return None
        token = morsel.value
        conn = get_conn()
        try:
            row = conn.execute(
                """
                SELECT u.id, u.username, u.name, u.role, s.expires_at
                FROM sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
            if not row:
                return None
            if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
                conn.commit()
                return None
            return {"id": row["id"], "username": row["username"], "name": row["name"], "role": row["role"], "token": token}
        finally:
            conn.close()

    def _require_auth(self, *allowed_roles: str) -> dict | None:
        user = self._current_user()
        if not user:
            self._send_json(HTTPStatus.UNAUTHORIZED, {"detail": "Authentication required"})
            return None
        if allowed_roles and user["role"] not in allowed_roles:
            self._send_json(HTTPStatus.FORBIDDEN, {"detail": "Owner access required"})
            return None
        return user

    def _serve_static(self, rel_path: str) -> None:
        if rel_path == "/" or rel_path == "":
            rel_path = "/index.html"
        safe_path = (STATIC_DIR / rel_path.lstrip("/")).resolve()
        if not str(safe_path).startswith(str(STATIC_DIR.resolve())) or not safe_path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found"})
            return
        ext = safe_path.suffix.lower()
        types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".json": "application/json",
        }
        self._send_bytes(HTTPStatus.OK, types.get(ext, "application/octet-stream"), safe_path.read_bytes())

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query)

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return

        if path == "/api/me":
            user = self._current_user()
            if not user:
                self._send_json(HTTPStatus.UNAUTHORIZED, {"detail": "Not signed in"})
                return
            self._send_json(HTTPStatus.OK, {
                "id": user["id"],
                "username": user["username"],
                "name": user["name"],
                "role": user["role"],
            })
            return

        if path == "/api/entries":
            # STRICT: Only owner can view entries and totals
            user = self._require_auth("owner")
            if not user:
                return
            try:
                where, args = build_entry_filter(params)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Invalid date filter"})
                return
            conn = get_conn()
            try:
                rows = conn.execute(
                    f"""
                    SELECT id, item_name, party_name, category, pieces,
                           gross_weight, less_weight, net_weight, labour, amount,
                           notes, user_id, entered_by, created_at
                    FROM entries
                    {where}
                    ORDER BY created_at DESC
                    LIMIT 5000
                    """,
                    args,
                ).fetchall()
                entries = [dict(r) for r in rows]
                totals = {
                    "count": len(entries),
                    "total_pieces": sum(e["pieces"] for e in entries),
                    "total_gross_weight": round(sum(e["gross_weight"] for e in entries), 3),
                    "total_less_weight": round(sum(e["less_weight"] for e in entries), 3),
                    "total_net_weight": round(sum(e["net_weight"] for e in entries), 3),
                    "total_amount": round(sum(e["amount"] for e in entries), 2),
                }
                self._send_json(HTTPStatus.OK, {"entries": entries, "totals": totals})
            finally:
                conn.close()
            return

        if path == "/api/entries/csv":
            user = self._require_auth("owner")
            if not user:
                return
            try:
                where, args = build_entry_filter(params)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Invalid date filter"})
                return
            conn = get_conn()
            try:
                rows = conn.execute(
                    f"""
                    SELECT created_at, entered_by, item_name, party_name, category, pieces,
                           gross_weight, less_weight, net_weight, labour, amount, notes
                    FROM entries
                    {where}
                    ORDER BY created_at DESC
                    LIMIT 5000
                    """,
                    args,
                ).fetchall()
            finally:
                conn.close()
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow([
                "Date/Time (IST)", "Entered By", "Item Name", "Party / Customer",
                "Category", "Pieces", "Gross Weight (g)", "Less Weight (g)",
                "Net Weight (g)", "Labour Rate", "Amount", "Notes",
            ])
            for r in rows:
                ist_time = datetime.fromisoformat(r["created_at"]).astimezone(IST).strftime("%d %b %Y %I:%M %p")
                writer.writerow([
                    ist_time, r["entered_by"], r["item_name"], r["party_name"],
                    r["category"], r["pieces"], r["gross_weight"], r["less_weight"],
                    r["net_weight"], r["labour"], r["amount"], r["notes"],
                ])
            self._send_bytes(
                HTTPStatus.OK,
                "text/csv; charset=utf-8",
                buf.getvalue().encode("utf-8-sig"),
                {"Content-Disposition": 'attachment; filename="ambica-logs-entries.csv"'},
            )
            return

        if path == "/api/backup":
            user = self._require_auth("owner")
            if not user:
                return
            conn = get_conn()
            try:
                entries = [dict(r) for r in conn.execute("SELECT * FROM entries ORDER BY created_at DESC").fetchall()]
                users = [dict(r) for r in conn.execute("SELECT id, username, name, role, created_at FROM users").fetchall()]
            finally:
                conn.close()
            payload = json.dumps({
                "app": "Ambica Logs",
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "entries": entries,
                "users": users,
            }, indent=2).encode("utf-8")
            self._send_bytes(
                HTTPStatus.OK,
                "application/json; charset=utf-8",
                payload,
                {"Content-Disposition": 'attachment; filename="ambica-logs-backup.json"'},
            )
            return

        if path == "/api/users":
            user = self._require_auth("owner")
            if not user:
                return
            conn = get_conn()
            try:
                rows = conn.execute(
                    "SELECT id, username, name, role, created_at FROM users ORDER BY created_at ASC"
                ).fetchall()
                self._send_json(HTTPStatus.OK, {"users": [dict(r) for r in rows]})
            finally:
                conn.close()
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path

        if path == "/api/auth/login":
            try:
                data = self._read_json()
                username = str(data.get("username", "")).strip().lower()
                password = str(data.get("password", ""))
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})
                return

            conn = get_conn()
            try:
                row = conn.execute(
                    "SELECT id, username, name, password_hash, role FROM users WHERE LOWER(username) = ?",
                    (username,),
                ).fetchone()
                if not row or not verify_password(password, row["password_hash"]):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"detail": "Invalid username or password"})
                    return
                token = secrets.token_urlsafe(32)
                expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat()
                conn.execute(
                    "INSERT INTO sessions (token, user_id, expires_at) VALUES (?, ?, ?)",
                    (token, row["id"], expires),
                )
                conn.commit()
                cookie_val = f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_DAYS * 86400}"
                self._send_json(
                    HTTPStatus.OK,
                    {"id": row["id"], "username": row["username"], "name": row["name"], "role": row["role"]},
                    {"Set-Cookie": cookie_val},
                )
            finally:
                conn.close()
            return

        if path == "/api/auth/register":
            try:
                data = self._read_json()
                username = str(data.get("username", "")).strip().lower()
                name = str(data.get("name", "")).strip()
                password = str(data.get("password", ""))
                if len(username) < 3 or len(password) < 4 or not name:
                    raise ValueError("Name, username (3+ chars), and password (4+ chars) are required")
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})
                return

            conn = get_conn()
            try:
                exists = conn.execute("SELECT 1 FROM users WHERE LOWER(username) = ?", (username,)).fetchone()
                if exists:
                    self._send_json(HTTPStatus.CONFLICT, {"detail": "Username already exists"})
                    return
                uid = str(uuid.uuid4())
                now = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    "INSERT INTO users (id, username, name, password_hash, role, created_at) VALUES (?, ?, ?, ?, 'pending', ?)",
                    (uid, username, name[:80], hash_password(password), now),
                )
                conn.commit()
                self._send_json(HTTPStatus.CREATED, {"ok": True, "role": "pending"})
            finally:
                conn.close()
            return

        if path == "/api/auth/logout":
            user = self._current_user()
            if user:
                conn = get_conn()
                try:
                    conn.execute("DELETE FROM sessions WHERE token = ?", (user["token"],))
                    conn.commit()
                finally:
                    conn.close()
            self._send_json(
                HTTPStatus.OK,
                {"ok": True},
                {"Set-Cookie": f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"},
            )
            return

        if path == "/api/auth/change-password":
            user = self._require_auth("owner")
            if not user:
                return
            try:
                data = self._read_json()
                current_pw = str(data.get("current_password", ""))
                new_pw = str(data.get("new_password", ""))
                if len(new_pw) < 4:
                    raise ValueError("New password must be at least 4 characters")
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})
                return
            conn = get_conn()
            try:
                row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
                if not row or not verify_password(current_pw, row["password_hash"]):
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"detail": "Current password is incorrect"})
                    return
                conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_pw), user["id"]))
                conn.commit()
                self._send_json(HTTPStatus.OK, {"ok": True})
            finally:
                conn.close()
            return

        if path == "/api/entries":
            # Both owner and entry users can add entries; pending users cannot
            user = self._require_auth("owner", "entry")
            if not user:
                return
            try:
                data = self._read_json()
                fields = compute_entry_fields(data)
            except ValueError as exc:
                self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"detail": str(exc)})
                return

            entry_id = str(uuid.uuid4())
            now = datetime.now(timezone.utc).isoformat()
            conn = get_conn()
            try:
                conn.execute(
                    """
                    INSERT INTO entries (
                        id, item_name, party_name, category, pieces,
                        gross_weight, less_weight, net_weight, labour, amount,
                        notes, user_id, entered_by, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_id,
                        fields["item_name"],
                        fields["party_name"],
                        fields["category"],
                        fields["pieces"],
                        fields["gross_weight"],
                        fields["less_weight"],
                        fields["net_weight"],
                        fields["labour"],
                        fields["amount"],
                        fields["notes"],
                        user["id"],
                        user["name"],
                        now,
                    ),
                )
                conn.commit()
                # Return minimal confirmation (no ledger/totals exposed to entry users)
                self._send_json(HTTPStatus.CREATED, {"ok": True, "id": entry_id})
            finally:
                conn.close()
            return

        if path == "/api/users":
            user = self._require_auth("owner")
            if not user:
                return
            try:
                data = self._read_json()
                username = str(data.get("username", "")).strip().lower()
                name = str(data.get("name", "")).strip()
                password = str(data.get("password", ""))
                role = str(data.get("role", "entry")).strip()
                if role not in ROLES:
                    raise ValueError("Invalid role")
                if len(username) < 3 or len(password) < 4 or not name:
                    raise ValueError("Name, username (3+ chars), and password (4+ chars) are required")
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})
                return

            conn = get_conn()
            try:
                exists = conn.execute("SELECT 1 FROM users WHERE LOWER(username) = ?", (username,)).fetchone()
                if exists:
                    self._send_json(HTTPStatus.CONFLICT, {"detail": "Username already exists"})
                    return
                uid = str(uuid.uuid4())
                now = datetime.now(timezone.utc).isoformat()
                conn.execute(
                    "INSERT INTO users (id, username, name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (uid, username, name[:80], hash_password(password), role, now),
                )
                conn.commit()
                self._send_json(HTTPStatus.CREATED, {"id": uid, "username": username, "name": name, "role": role})
            finally:
                conn.close()
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found"})

    def do_PATCH(self) -> None:
        path = urlparse(self.path).path

        if path.startswith("/api/entries/"):
            user = self._require_auth("owner")
            if not user:
                return
            entry_id = path.removeprefix("/api/entries/").strip("/")
            if not entry_id or "/" in entry_id:
                self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found"})
                return
            try:
                data = self._read_json()
                fields = compute_entry_fields(data)
                created_at = None
                if data.get("local_datetime"):
                    local = datetime.strptime(str(data["local_datetime"]), "%Y-%m-%dT%H:%M").replace(tzinfo=IST)
                    created_at = local.astimezone(timezone.utc).isoformat()
            except ValueError as exc:
                self._send_json(HTTPStatus.UNPROCESSABLE_ENTITY, {"detail": str(exc)})
                return

            conn = get_conn()
            try:
                if created_at:
                    res = conn.execute(
                        """
                        UPDATE entries SET
                            item_name=?, party_name=?, category=?, pieces=?,
                            gross_weight=?, less_weight=?, net_weight=?, labour=?, amount=?,
                            notes=?, created_at=?
                        WHERE id=?
                        """,
                        (
                            fields["item_name"], fields["party_name"], fields["category"], fields["pieces"],
                            fields["gross_weight"], fields["less_weight"], fields["net_weight"],
                            fields["labour"], fields["amount"], fields["notes"], created_at, entry_id,
                        ),
                    )
                else:
                    res = conn.execute(
                        """
                        UPDATE entries SET
                            item_name=?, party_name=?, category=?, pieces=?,
                            gross_weight=?, less_weight=?, net_weight=?, labour=?, amount=?,
                            notes=?
                        WHERE id=?
                        """,
                        (
                            fields["item_name"], fields["party_name"], fields["category"], fields["pieces"],
                            fields["gross_weight"], fields["less_weight"], fields["net_weight"],
                            fields["labour"], fields["amount"], fields["notes"], entry_id,
                        ),
                    )
                conn.commit()
                if res.rowcount == 0:
                    self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Entry not found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True})
            finally:
                conn.close()
            return

        if path.startswith("/api/users/") and path.endswith("/password"):
            user = self._require_auth("owner")
            if not user:
                return
            target_id = path.removeprefix("/api/users/").removesuffix("/password").strip("/")
            try:
                data = self._read_json()
                new_pw = str(data.get("new_password", ""))
                if len(new_pw) < 4:
                    raise ValueError("New password must be at least 4 characters")
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})
                return
            conn = get_conn()
            try:
                res = conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_pw), target_id))
                conn.commit()
                if res.rowcount == 0:
                    self._send_json(HTTPStatus.NOT_FOUND, {"detail": "User not found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True})
            finally:
                conn.close()
            return

        if path.startswith("/api/users/") and path.endswith("/role"):
            user = self._require_auth("owner")
            if not user:
                return
            target_id = path.removeprefix("/api/users/").removesuffix("/role").strip("/")
            try:
                data = self._read_json()
                new_role = str(data.get("role", "")).strip()
                if new_role not in ROLES:
                    raise ValueError("Invalid role")
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})
                return

            conn = get_conn()
            try:
                target = conn.execute("SELECT id, role FROM users WHERE id = ?", (target_id,)).fetchone()
                if not target:
                    self._send_json(HTTPStatus.NOT_FOUND, {"detail": "User not found"})
                    return
                if target["role"] == "owner" and new_role != "owner":
                    row = conn.execute("SELECT COUNT(*) AS cnt FROM users WHERE role = 'owner'").fetchone()
                    owners = row["cnt"] if isinstance(row, dict) else row[0]
                    if owners <= 1:
                        self._send_json(HTTPStatus.CONFLICT, {"detail": "Keep at least one owner account"})
                        return
                conn.execute("UPDATE users SET role = ? WHERE id = ?", (new_role, target_id))
                conn.commit()
                self._send_json(HTTPStatus.OK, {"id": target_id, "role": new_role})
            finally:
                conn.close()
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found"})

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path

        if path.startswith("/api/entries/"):
            user = self._require_auth("owner")
            if not user:
                return
            entry_id = path.removeprefix("/api/entries/").strip("/")
            conn = get_conn()
            try:
                res = conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
                conn.commit()
                if res.rowcount == 0:
                    self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Entry not found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True})
            finally:
                conn.close()
            return

        if path.startswith("/api/users/"):
            user = self._require_auth("owner")
            if not user:
                return
            target_id = path.removeprefix("/api/users/").strip("/")
            if target_id == user["id"]:
                self._send_json(HTTPStatus.CONFLICT, {"detail": "Cannot delete your own account"})
                return
            conn = get_conn()
            try:
                res = conn.execute("DELETE FROM users WHERE id = ?", (target_id,))
                conn.commit()
                if res.rowcount == 0:
                    self._send_json(HTTPStatus.NOT_FOUND, {"detail": "User not found"})
                    return
                self._send_json(HTTPStatus.OK, {"ok": True})
            finally:
                conn.close()
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found"})


def run_server(port: int = 8000, host: str = "0.0.0.0") -> None:
    init_db()
    server = ThreadingHTTPServer((host, port), WTLogHandler)
    print(f"Ambica Logs server running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "0.0.0.0")
    run_server(port, host)
