import datetime
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, quote_plus, unquote, urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

# ==============================================================================
# 1. CẤU HÌNH ĐƯỜNG DẪN & MÔI TRƯỜNG
# ==============================================================================
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.path.dirname(os.path.abspath(__file__))

DB_PATH = os.path.join(BASE_DIR, "wxs_gpt.db")
APP_STATIC_DIR = os.path.join(APP_DIR, "static")
ROOT_STATIC_DIR = os.path.join(BASE_DIR, "static")
AUDIO_DIR = os.path.join(APP_STATIC_DIR, "audio")
TEMPLATES_DIR = os.path.join(BASE_DIR, "templates")
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")

os.makedirs(APP_STATIC_DIR, exist_ok=True)
os.makedirs(AUDIO_DIR, exist_ok=True)
os.makedirs(TEMPLATES_DIR, exist_ok=True)

for filename in ("avatar.jpeg", "avatar.jpg", "avatar.png", "blackhole.gif"):
    src_file = os.path.join(ROOT_STATIC_DIR, filename)
    dst_file = os.path.join(APP_STATIC_DIR, filename)
    if os.path.isfile(src_file) and not os.path.isfile(dst_file):
        try:
            shutil.copy2(src_file, dst_file)
        except OSError:
            pass

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_MODEL = os.getenv("WXS_DEFAULT_MODEL", "wxs-fast")
FALLBACK_MODEL = "huihui_ai/qwen3-abliterated:8b"
ADMIN_SECRET_CODE = os.getenv("WXS_ADMIN_CODE", "1211842015")

DEFAULT_CREDITS = 500
ADMIN_CREDITS = 100000
MESSAGE_COST = 100
DEFAULT_NUM_CTX = int(os.getenv("WXS_NUM_CTX", "2048"))
DEFAULT_NUM_PREDICT = int(os.getenv("WXS_NUM_PREDICT", "1024"))

SYSTEM_PROMPT = os.getenv(
    "WXS_SYSTEM_PROMPT",
    "/no_think\n"
    "Trả lời thẳng vào vấn đề ngay từ câu đầu tiên. Không chào hỏi, không xin lỗi, "
    "không giải thích lan man hay vòng vo, không lặp lại nguyên văn câu trả lời cũ. "
    "Khi được hỏi prompt, ý tưởng hoặc code, xuất thẳng nội dung hoàn chỉnh, rõ ràng, "
    "không lặp lại cùng một đoạn mẫu. Ưu tiên tiếng Việt khi người dùng dùng tiếng Việt.",
)

AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".webm")

# ==============================================================================
# 2. KHỞI TẠO FASTAPI, STATIC FILES & TEMPLATES
# ==============================================================================
app = FastAPI(title="WXS-GPT // Dark AI System", version="6.5.0")

app.mount("/static", StaticFiles(directory=APP_STATIC_DIR), name="static")
templates = Jinja2Templates(directory=TEMPLATES_DIR)

_http_client: Optional[httpx.AsyncClient] = None


def get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=240.0, write=30.0, pool=15.0),
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
    return _http_client


@app.on_event("shutdown")
async def on_shutdown() -> None:
    global _http_client
    if _http_client is not None and not _http_client.is_closed:
        await _http_client.aclose()


# ==============================================================================
# 3. KẾT NỐI & KHỞI TẠO CƠ SỞ DỮ LIỆU SQLITE
# ==============================================================================
def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def _ensure_column(cur: sqlite3.Cursor, table: str, column: str, definition: str) -> None:
    cols = [r["name"] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()]
    if column not in cols:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def hash_password(password: str, salt: Optional[str] = None) -> str:
    clean_salt = salt or secrets.token_hex(8)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        clean_salt.encode("utf-8"),
        120_000,
    ).hex()
    return f"{clean_salt}${digest}"


def verify_password(password: str, stored_hash: Optional[str]) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    salt, expected = stored_hash.split("$", 1)
    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        120_000,
    ).hex()
    return secrets.compare_digest(actual, expected)


def init_db() -> None:
    conn = get_db()
    cur = conn.cursor()

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT 'user',
            credits INTEGER NOT NULL DEFAULT 500,
            banned_at TEXT,
            banned_until TEXT,
            ban_duration_label TEXT,
            ban_reason TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL DEFAULT 'guest',
            title TEXT NOT NULL DEFAULT 'Cuộc trò chuyện mới',
            messages_json TEXT NOT NULL DEFAULT '[]',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS tracks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )

    _ensure_column(cur, "users", "password_hash", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(cur, "users", "role", "TEXT NOT NULL DEFAULT 'user'")
    _ensure_column(cur, "users", "credits", "INTEGER NOT NULL DEFAULT 500")
    _ensure_column(cur, "users", "banned_at", "TEXT")
    _ensure_column(cur, "users", "banned_until", "TEXT")
    _ensure_column(cur, "users", "ban_duration_label", "TEXT")
    _ensure_column(cur, "users", "ban_reason", "TEXT")
    _ensure_column(cur, "conversations", "username", "TEXT NOT NULL DEFAULT 'guest'")
    _ensure_column(cur, "conversations", "title", "TEXT NOT NULL DEFAULT 'Cuộc trò chuyện mới'")
    _ensure_column(cur, "conversations", "messages_json", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(cur, "conversations", "updated_at", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP")

    admin_row = cur.execute("SELECT password_hash FROM users WHERE username = 'admin'").fetchone()
    if admin_row is None:
        cur.execute(
            """
            INSERT INTO users (username, password_hash, role, credits)
            VALUES ('admin', ?, 'admin', ?)
            """,
            (hash_password(ADMIN_SECRET_CODE), ADMIN_CREDITS),
        )
    elif not admin_row["password_hash"]:
        cur.execute(
            "UPDATE users SET password_hash = ?, role = 'admin' WHERE username = 'admin'",
            (hash_password(ADMIN_SECRET_CODE),),
        )

    conn.commit()
    conn.close()


init_db()


# ==============================================================================
# 4. PYDANTIC SCHEMAS
# ==============================================================================
class AuthPayload(BaseModel):
    username: str
    password: Optional[str] = None
    code_secret: Optional[str] = None


class TrackPayload(BaseModel):
    title: str
    url: str


class ConversationSavePayload(BaseModel):
    id: str
    username: str
    title: str
    messages: List[Dict[str, Any]]


class ChatPayload(BaseModel):
    username: str
    model: Optional[str] = None
    messages: List[Dict[str, Any]]


# ==============================================================================
# 5. HÀM XỬ LÝ TÀI KHOẢN, MẬT KHẨU, LỆNH /BANNED, /UNBAN, /BANLIST & /OGIVE
# ==============================================================================
DURATION_UNIT_PATTERN = (
    r"s|sec|secs|second|seconds|giay|giây|"
    r"m|min|mins|minute|minutes|phut|phút|"
    r"h|hr|hrs|hour|hours|gio|giờ|"
    r"d|day|days|ngay|ngày|"
    r"w|wk|wks|week|weeks|tuan|tuần|"
    r"mo|mos|mon|mons|month|months|thang|tháng|"
    r"y|yr|yrs|year|years|nam|năm"
)

VI_WEEKDAYS = [
    "Thứ Hai",
    "Thứ Ba",
    "Thứ Tư",
    "Thứ Năm",
    "Thứ Sáu",
    "Thứ Bảy",
    "Chủ Nhật",
]


def _normalize_name(name: str) -> str:
    cleaned = (name or "").strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:].strip()
    return re.sub(r"\s+", " ", cleaned).lower()


def _now_local() -> datetime.datetime:
    return datetime.datetime.now().astimezone()


def _format_full_vietnamese_timestamp(dt_iso: Optional[str]) -> str:
    if not dt_iso:
        dt = _now_local()
    else:
        try:
            parsed = datetime.datetime.fromisoformat(dt_iso)
            if parsed.tzinfo is None:
                dt = parsed.replace(tzinfo=datetime.timezone.utc).astimezone()
            else:
                dt = parsed.astimezone()
        except ValueError:
            return dt_iso

    weekday_name = VI_WEEKDAYS[dt.weekday()]
    return f"{weekday_name}, {dt.strftime('%d/%m/%Y %H:%M:%S')}"


def _find_user_rows(cur: sqlite3.Cursor, candidate_name: str) -> List[sqlite3.Row]:
    norm = _normalize_name(candidate_name)
    if not norm:
        return []
    rows = cur.execute(
        """
        SELECT username, password_hash, role, credits, banned_at, banned_until, ban_duration_label, ban_reason
        FROM users
        """
    ).fetchall()
    return [r for r in rows if _normalize_name(r["username"]) == norm]


def _find_user_row(cur: sqlite3.Cursor, candidate_name: str) -> Optional[sqlite3.Row]:
    matches = _find_user_rows(cur, candidate_name)
    if not matches:
        return None
    raw_clean = re.sub(r"\s+", " ", (candidate_name or "").strip())
    for r in matches:
        if r["username"] == raw_clean:
            return r
    return matches[0]


def get_active_ban_card(row: sqlite3.Row) -> Optional[Dict[str, str]]:
    raw_until = row["banned_until"] if "banned_until" in row.keys() else None
    if not raw_until:
        return None
    try:
        until_dt = datetime.datetime.fromisoformat(raw_until)
        if until_dt.tzinfo is None:
            until_dt = until_dt.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return None

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    if until_dt <= now_utc:
        return None

    banned_at_raw = row["banned_at"] if "banned_at" in row.keys() else None
    duration_label = (
        row["ban_duration_label"]
        if "ban_duration_label" in row.keys() and row["ban_duration_label"]
        else "Không rõ thời hạn"
    )
    reason = (
        row["ban_reason"]
        if "ban_reason" in row.keys() and row["ban_reason"]
        else "Không có lý do cụ thể"
    )

    return {
        "username": row["username"],
        "banned_at": _format_full_vietnamese_timestamp(banned_at_raw),
        "duration": duration_label.strip(),
        "reason": reason.strip(),
    }


def _ban_detail_dict(ban_card: Dict[str, str]) -> Dict[str, str]:
    return {
        "code": "BANNED",
        "username": ban_card.get("username", ""),
        "banned_at": ban_card["banned_at"],
        "duration": ban_card["duration"],
        "reason": ban_card["reason"],
        "message": (
            f"Thời gian lúc ban: {ban_card['banned_at']} | "
            f"Thời gian bị ban: {ban_card['duration']} | "
            f"Lý do: {ban_card['reason']}"
        ),
    }


def _ban_http_exception(ban_card: Dict[str, str]) -> HTTPException:
    return HTTPException(status_code=403, detail=_ban_detail_dict(ban_card))


# ==============================================================================
# 5.1 MIDDLEWARE CHẶN TÀI KHOẢN BỊ BAN TRÊN MỌI REQUEST
# ==============================================================================
@app.middleware("http")
async def enforce_ban_middleware(request: Request, call_next):
    path = request.url.path
    target_user = ""

    if path.startswith("/api/user/"):
        target_user = path[len("/api/user/") :].strip()
    elif path.startswith("/api/conversations") and request.method == "GET":
        target_user = (request.query_params.get("username") or "").strip()
    elif path in ("/api/chat", "/api/conversations") and request.method == "POST":
        try:
            body_bytes = await request.body()
            request._body = body_bytes
            if body_bytes:
                payload_obj = json.loads(body_bytes.decode("utf-8"))
                target_user = (payload_obj.get("username") or "").strip()
        except Exception:
            target_user = ""

    if target_user:
        conn = get_db()
        try:
            cur = conn.cursor()
            for row in _find_user_rows(cur, target_user):
                ban_card = get_active_ban_card(row)
                if ban_card is not None:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": _ban_detail_dict(ban_card)},
                    )
        finally:
            conn.close()

    return await call_next(request)


def parse_duration_token(token: str) -> Optional[datetime.timedelta]:
    cleaned = re.sub(r"\s+", " ", token.strip().lower())
    m = re.fullmatch(rf"(\d+)\s*({DURATION_UNIT_PATTERN})", cleaned)
    if not m:
        return None
    val = int(m.group(1))
    unit = m.group(2)
    if val <= 0:
        return None
    if unit in ("s", "sec", "secs", "second", "seconds", "giay", "giây"):
        return datetime.timedelta(seconds=val)
    if unit in ("m", "min", "mins", "minute", "minutes", "phut", "phút"):
        return datetime.timedelta(minutes=val)
    if unit in ("h", "hr", "hrs", "hour", "hours", "gio", "giờ"):
        return datetime.timedelta(hours=val)
    if unit in ("d", "day", "days", "ngay", "ngày"):
        return datetime.timedelta(days=val)
    if unit in ("w", "wk", "wks", "week", "weeks", "tuan", "tuần"):
        return datetime.timedelta(weeks=val)
    if unit in ("mo", "mos", "mon", "mons", "month", "months", "thang", "tháng"):
        return datetime.timedelta(days=val * 30)
    if unit in ("y", "yr", "yrs", "year", "years", "nam", "năm"):
        return datetime.timedelta(days=val * 365)
    return None


def parse_banned_command(raw_command: str) -> Optional[Tuple[str, datetime.timedelta, str, str]]:
    text = raw_command.strip()
    m = re.match(r"^/banned\s+(.+)$", text, flags=re.IGNORECASE)
    if not m:
        return None

    body = m.group(1).strip()
    dur_match = re.search(
        rf"\s+(\d+\s*(?:{DURATION_UNIT_PATTERN}))(?:\s+(.*))?$",
        body,
        flags=re.IGNORECASE,
    )
    if not dur_match:
        return None

    label = re.sub(r"\s+", " ", dur_match.group(1).strip())
    td = parse_duration_token(label)
    if td is None:
        return None

    target_user = body[: dur_match.start()].strip()
    if target_user.startswith("@"):
        target_user = target_user[1:].strip()
    target_user = re.sub(r"\s+", " ", target_user)
    if not target_user:
        return None

    reason = (dur_match.group(2) or "").strip() or "Vi phạm quy định hệ thống"
    return target_user, td, label, reason


def register_user_account(
    username: str,
    password: Optional[str] = None,
    code_secret: Optional[str] = None,
) -> Dict[str, Any]:
    clean_user = re.sub(r"\s+", " ", (username or "").strip())
    if not clean_user:
        raise HTTPException(status_code=400, detail="Tên người dùng không được để trống.")

    provided_pw = (password or "").strip()
    provided_secret = (code_secret or "").strip()
    is_valid_secret = bool(provided_secret and provided_secret == ADMIN_SECRET_CODE)

    conn = get_db()
    cur = conn.cursor()
    row = _find_user_row(cur, clean_user)

    if row is not None:
        conn.close()
        raise HTTPException(
            status_code=409,
            detail=f"Tài khoản '{row['username']}' đã tồn tại. Hãy bấm Đăng nhập.",
        )

    if clean_user.lower() == "admin" and not is_valid_secret:
        conn.close()
        raise HTTPException(
            status_code=403,
            detail="Không thể đăng ký tài khoản admin khi thiếu CODE SECRET hợp lệ.",
        )

    effective_pw = provided_pw or (ADMIN_SECRET_CODE if is_valid_secret else "")
    if not effective_pw:
        conn.close()
        raise HTTPException(status_code=400, detail="Vui lòng nhập mật khẩu để đăng ký tài khoản.")

    role = "admin" if is_valid_secret else "user"
    credits = ADMIN_CREDITS if role == "admin" else DEFAULT_CREDITS

    cur.execute(
        """
        INSERT INTO users (username, password_hash, role, credits)
        VALUES (?, ?, ?, ?)
        """,
        (clean_user, hash_password(effective_pw), role, credits),
    )
    conn.commit()
    conn.close()
    return {"username": clean_user, "role": role, "credits": credits}


def login_existing_user(
    username: str,
    password: Optional[str] = None,
    code_secret: Optional[str] = None,
) -> Dict[str, Any]:
    clean_user = re.sub(r"\s+", " ", (username or "").strip())
    if not clean_user:
        raise HTTPException(status_code=400, detail="Tên người dùng không được để trống.")

    provided_pw = (password or "").strip()
    provided_secret = (code_secret or "").strip()
    is_valid_secret = bool(provided_secret and provided_secret == ADMIN_SECRET_CODE)

    conn = get_db()
    cur = conn.cursor()
    matches = _find_user_rows(cur, clean_user)

    if not matches:
        conn.close()
        raise HTTPException(
            status_code=404,
            detail=f"Tài khoản '{clean_user}' chưa tồn tại. Hãy bấm Đăng kí để tạo tài khoản mới.",
        )

    for m_row in matches:
        ban_card = get_active_ban_card(m_row)
        if ban_card is not None:
            conn.close()
            raise _ban_http_exception(ban_card)

    row = _find_user_row(cur, clean_user)
    actual_username = row["username"]
    role = row["role"]
    credits = int(row["credits"])
    stored_hash = row["password_hash"]

    if role == "admin" or actual_username.lower() == "admin":
        auth_ok = is_valid_secret or (bool(provided_pw) and verify_password(provided_pw, stored_hash))
        if not auth_ok:
            conn.close()
            raise HTTPException(
                status_code=403,
                detail="Sai mật khẩu hoặc thiếu CODE SECRET cho tài khoản ADMIN.",
            )
        if is_valid_secret and not verify_password(ADMIN_SECRET_CODE, stored_hash):
            cur.execute(
                "UPDATE users SET password_hash = ?, role = 'admin', credits = MAX(credits, ?) WHERE username = ?",
                (hash_password(ADMIN_SECRET_CODE), ADMIN_CREDITS, actual_username),
            )
            credits = max(credits, ADMIN_CREDITS)
            conn.commit()
        role = "admin"
    else:
        if not provided_pw:
            conn.close()
            raise HTTPException(status_code=400, detail="Vui lòng nhập mật khẩu để đăng nhập.")
        if stored_hash and not verify_password(provided_pw, stored_hash):
            conn.close()
            raise HTTPException(status_code=401, detail="Sai mật khẩu tài khoản.")
        if not stored_hash and provided_pw:
            cur.execute(
                "UPDATE users SET password_hash = ? WHERE username = ?",
                (hash_password(provided_pw), actual_username),
            )
            conn.commit()

    conn.close()
    return {"username": actual_username, "role": role, "credits": credits}


def get_user_snapshot(username: str) -> Dict[str, Any]:
    clean_user = re.sub(r"\s+", " ", (username or "").strip())
    if not clean_user:
        raise HTTPException(status_code=400, detail="Tên người dùng không được để trống.")

    conn = get_db()
    cur = conn.cursor()
    matches = _find_user_rows(cur, clean_user)
    conn.close()

    if not matches:
        raise HTTPException(status_code=404, detail="Tài khoản không tồn tại.")

    for m_row in matches:
        ban_card = get_active_ban_card(m_row)
        if ban_card is not None:
            raise _ban_http_exception(ban_card)

    row = matches[0]
    return {
        "username": row["username"],
        "role": row["role"],
        "credits": int(row["credits"]),
    }


def execute_ban_command(actor_username: str, raw_command: str) -> Dict[str, Any]:
    actor = get_user_snapshot(actor_username)
    if (actor.get("role") or "").lower() != "admin":
        raise HTTPException(
            status_code=403,
            detail="Chỉ tài khoản có quyền ADMIN mới được sử dụng lệnh /banned.",
        )

    parsed = parse_banned_command(raw_command)
    if parsed is None:
        return {
            "reply": (
                "Sai cú pháp. Dùng:\n"
                "`/banned @ten_nguoi_dung <thoi_gian> <ly_do>`\n"
                "Ví dụ: `/banned @Wo Xiang Si 1 min spam` hoặc `/banned @nam 7 days vi phạm`"
            ),
            "credits": actor["credits"],
        }

    raw_target, duration, duration_label, reason = parsed
    if _normalize_name(raw_target) == "admin" or _normalize_name(raw_target) == _normalize_name(actor["username"]):
        return {
            "reply": "Không thể cấm tài khoản ADMIN đang hoạt động.",
            "credits": actor["credits"],
        }

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    until_utc = now_utc + duration
    banned_at_iso = now_utc.isoformat()
    until_iso = until_utc.isoformat()

    conn = get_db()
    cur = conn.cursor()
    matches = _find_user_rows(cur, raw_target)
    target_name = matches[0]["username"] if matches else raw_target

    if not matches:
        cur.execute(
            """
            INSERT INTO users (username, password_hash, role, credits, banned_at, banned_until, ban_duration_label, ban_reason)
            VALUES (?, '', 'user', ?, ?, ?, ?, ?)
            """,
            (target_name, DEFAULT_CREDITS, banned_at_iso, until_iso, duration_label, reason),
        )
    else:
        for m_row in matches:
            cur.execute(
                """
                UPDATE users
                SET banned_at = ?, banned_until = ?, ban_duration_label = ?, ban_reason = ?
                WHERE username = ?
                """,
                (banned_at_iso, until_iso, duration_label, reason, m_row["username"]),
            )
    conn.commit()
    conn.close()

    formatted_time = _format_full_vietnamese_timestamp(banned_at_iso)

    return {
        "reply": (
            f"Đã cấm tài khoản **{target_name}**.\n"
            f"- Thời gian lúc ban: `{formatted_time}`\n"
            f"- Thời gian bị ban: `{duration_label}`\n"
            f"- Lý do: `{reason}`"
        ),
        "ban_card": {
            "username": target_name,
            "banned_at": formatted_time,
            "duration": duration_label,
            "reason": reason,
        },
        "credits": actor["credits"],
    }


def execute_unban_command(actor_username: str, raw_command: str) -> Dict[str, Any]:
    actor = get_user_snapshot(actor_username)
    if (actor.get("role") or "").lower() != "admin":
        raise HTTPException(
            status_code=403,
            detail="Chỉ tài khoản có quyền ADMIN mới được sử dụng lệnh /unban.",
        )

    m = re.match(r"^/unban\s+(.+)$", raw_command.strip(), flags=re.IGNORECASE)
    if not m:
        return {
            "reply": "Sai cú pháp. Dùng: `/unban @ten_nguoi_dung` (ví dụ: `/unban @Wo Xiang Si`)",
            "credits": actor["credits"],
        }

    raw_target = m.group(1).strip()
    if raw_target.startswith("@"):
        raw_target = raw_target[1:].strip()
    raw_target = re.sub(r"\s+", " ", raw_target)
    if not raw_target:
        return {
            "reply": "Vui lòng nhập tên tài khoản cần gỡ cấm.",
            "credits": actor["credits"],
        }

    conn = get_db()
    cur = conn.cursor()
    matches = _find_user_rows(cur, raw_target)
    if not matches:
        conn.close()
        return {
            "reply": f"Không tìm thấy tài khoản `{raw_target}` trong hệ thống.",
            "credits": actor["credits"],
        }

    target_name = matches[0]["username"]
    for m_row in matches:
        cur.execute(
            """
            UPDATE users
            SET banned_at = NULL,
                banned_until = NULL,
                ban_duration_label = NULL,
                ban_reason = NULL
            WHERE username = ?
            """,
            (m_row["username"],),
        )
    conn.commit()
    conn.close()

    return {
        "reply": f"Đã gỡ cấm (unban) cho tài khoản **{target_name}**.",
        "credits": actor["credits"],
    }


def execute_banlist_command(actor_username: str) -> Dict[str, Any]:
    actor = get_user_snapshot(actor_username)
    if (actor.get("role") or "").lower() != "admin":
        raise HTTPException(
            status_code=403,
            detail="Chỉ tài khoản có quyền ADMIN mới được sử dụng lệnh /banlist.",
        )

    conn = get_db()
    cur = conn.cursor()
    rows = cur.execute(
        """
        SELECT username, banned_at, banned_until, ban_duration_label, ban_reason
        FROM users
        ORDER BY username ASC
        """
    ).fetchall()
    conn.close()

    active_items: List[str] = []
    for r in rows:
        ban_card = get_active_ban_card(r)
        if ban_card is not None:
            active_items.append(
                f"{len(active_items) + 1}. **@{ban_card['username']}**\n"
                f"   - Thời gian lúc ban: `{ban_card['banned_at']}`\n"
                f"   - Thời gian bị ban: `{ban_card['duration']}`\n"
                f"   - Lý do: `{ban_card['reason']}`"
            )

    if not active_items:
        return {
            "reply": "Hiện không có tài khoản nào đang bị ban.",
            "credits": actor["credits"],
        }

    return {
        "reply": f"Danh sách tài khoản đang bị ban ({len(active_items)}):\n\n" + "\n\n".join(active_items),
        "credits": actor["credits"],
    }


def execute_ogive_transfer(sender_username: str, raw_command: str) -> Dict[str, Any]:
    sender = get_user_snapshot(sender_username)
    match = re.match(r"^/ogive\s+(.+?)\s+(\d+)\s*$", raw_command.strip(), flags=re.IGNORECASE)
    if not match:
        return {
            "reply": "Sai cú pháp. Dùng: `/ogive <username> <so_credit>`",
            "credits": sender["credits"],
        }

    raw_target = match.group(1).strip()
    if raw_target.startswith("@"):
        raw_target = raw_target[1:].strip()
    raw_target = re.sub(r"\s+", " ", raw_target)
    amount = int(match.group(2))
    if not raw_target or amount <= 0:
        return {
            "reply": "Tên tài khoản không hợp lệ hoặc số credit phải lớn hơn 0.",
            "credits": sender["credits"],
        }

    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute("BEGIN IMMEDIATE")
        matched_target = _find_user_row(cur, raw_target)
        target_name = matched_target["username"] if matched_target is not None else raw_target

        if matched_target is None:
            cur.execute(
                "INSERT INTO users (username, password_hash, role, credits) VALUES (?, '', 'user', ?)",
                (target_name, DEFAULT_CREDITS),
            )

        sender_row = _find_user_row(cur, sender["username"])
        current_credits = int(sender_row["credits"]) if sender_row else 0
        is_admin = (sender_row["role"] if sender_row else "") == "admin"

        if not is_admin and current_credits < amount:
            conn.rollback()
            return {
                "reply": f"Không đủ credit (hiện có {current_credits}, cần {amount}).",
                "credits": current_credits,
            }

        if not is_admin:
            cur.execute(
                "UPDATE users SET credits = credits - ? WHERE username = ?",
                (amount, sender["username"]),
            )

        cur.execute(
            "UPDATE users SET credits = credits + ? WHERE username = ?",
            (amount, target_name),
        )

        new_sender_credits = int(
            cur.execute(
                "SELECT credits FROM users WHERE username = ?",
                (sender["username"],),
            ).fetchone()["credits"]
        )
        new_target_credits = int(
            cur.execute(
                "SELECT credits FROM users WHERE username = ?",
                (target_name,),
            ).fetchone()["credits"]
        )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {
        "reply": (
            f"Đã chuyển/cấp **{amount}** credits cho `{target_name}` (số dư mới: **{new_target_credits}**).\n"
            f"Số dư của `{sender['username']}`: **{new_sender_credits}** credits."
        ),
        "credits": new_sender_credits,
    }


# ==============================================================================
# 6. ROUTES GIAO DIỆN (/ & /APP) & TÀI KHOẢN & MODEL
# ==============================================================================
def _render_index_page(request: Request):
    template_file = os.path.join(TEMPLATES_DIR, "index.html")
    if os.path.isfile(template_file):
        return templates.TemplateResponse(request, "index.html", {})
    alt_file = os.path.join(FRONTEND_DIR, "index.html")
    if os.path.isfile(alt_file):
        with open(alt_file, "r", encoding="utf-8") as f:
            return HTMLResponse(content=f.read())
    raise HTTPException(status_code=404, detail="Không tìm thấy index.html")


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return _render_index_page(request)


@app.get("/app", response_class=HTMLResponse)
def app_page(request: Request):
    return _render_index_page(request)


@app.post("/api/register")
def register(payload: AuthPayload):
    user = register_user_account(
        payload.username,
        password=payload.password,
        code_secret=payload.code_secret,
    )
    return {"ok": True, "user": user}


@app.post("/api/login")
def login(payload: AuthPayload):
    user = login_existing_user(
        payload.username,
        password=payload.password,
        code_secret=payload.code_secret,
    )
    return {"ok": True, "user": user}


@app.get("/api/user/{username}")
def get_user_info(username: str):
    return get_user_snapshot(username)


@app.get("/api/models")
async def list_models():
    try:
        client = get_http_client()
        resp = await client.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=5.0)
        resp.raise_for_status()
        data = resp.json()
        models = [m.get("name") for m in data.get("models", []) if m.get("name")]
        if DEFAULT_MODEL not in models:
            models.insert(0, DEFAULT_MODEL)
        if FALLBACK_MODEL not in models:
            models.append(FALLBACK_MODEL)
        return {"online": True, "models": models, "default": DEFAULT_MODEL}
    except Exception:
        return {
            "online": False,
            "models": [DEFAULT_MODEL, FALLBACK_MODEL],
            "default": DEFAULT_MODEL,
        }


# ==============================================================================
# 7. ROUTES DANH SÁCH NHẠC VĨNH VIỄN (SQLITE + THƯ MỤC LOCAL)
# ==============================================================================
def _normalize_track_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip().strip('"').strip("'")
    if not cleaned:
        return ""
    if cleaned.startswith(("http://", "https://", "/")):
        return cleaned
    filename = os.path.basename(cleaned)
    return f"/static/audio/{quote(filename)}"


def _all_audio_dirs() -> List[str]:
    dirs = [AUDIO_DIR]
    extra = os.path.join(ROOT_STATIC_DIR, "audio")
    if os.path.abspath(extra) != os.path.abspath(AUDIO_DIR):
        dirs.append(extra)
    return dirs


@app.get("/api/tracks")
def get_tracks():
    conn = get_db()
    rows = conn.execute("SELECT id, title, url FROM tracks ORDER BY id ASC").fetchall()
    conn.close()
    return [dict(r) for r in rows]


@app.post("/api/tracks")
def create_track(payload: TrackPayload):
    title = (payload.title or "").strip()
    url = _normalize_track_url(payload.url)
    if not title or not url:
        raise HTTPException(status_code=400, detail="Thiếu tên bài nhạc hoặc đường dẫn file/link.")

    conn = get_db()
    cur = conn.cursor()
    cur.execute("INSERT INTO tracks (title, url) VALUES (?, ?)", (title, url))
    conn.commit()
    new_id = cur.lastrowid
    conn.close()
    return {"id": new_id, "title": title, "url": url}


@app.post("/api/tracks/scan")
def scan_local_tracks():
    conn = get_db()
    cur = conn.cursor()
    existing_rows = cur.execute("SELECT id, title, url FROM tracks").fetchall()
    existing_urls = {r["url"] for r in existing_rows}

    added: List[Dict[str, Any]] = []
    for folder in _all_audio_dirs():
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            fpath = os.path.join(folder, fname)
            if not os.path.isfile(fpath):
                continue
            if not fname.lower().endswith(AUDIO_EXTENSIONS):
                continue
            url = f"/static/audio/{quote(fname)}"
            if url in existing_urls:
                continue
            title = os.path.splitext(fname)[0].replace("_", " ").replace("-", " ").strip() or fname
            cur.execute("INSERT INTO tracks (title, url) VALUES (?, ?)", (title, url))
            added.append({"id": cur.lastrowid, "title": title, "url": url})
            existing_urls.add(url)

    conn.commit()
    rows = cur.execute("SELECT id, title, url FROM tracks ORDER BY id ASC").fetchall()
    conn.close()
    return {"added": len(added), "tracks": [dict(r) for r in rows]}


@app.post("/api/tracks/upload")
async def upload_local_track(file: UploadFile = File(...)):
    raw_name = os.path.basename(file.filename or "").strip()
    if not raw_name or not raw_name.lower().endswith(AUDIO_EXTENSIONS):
        raise HTTPException(
            status_code=400,
            detail="Chỉ hỗ trợ file nhạc (.mp3, .wav, .ogg, .m4a, .flac, .aac).",
        )

    safe_name = re.sub(r'[<>:"/\\|?*]+', "_", raw_name)
    dst_path = os.path.join(AUDIO_DIR, safe_name)
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="File nhạc rỗng.")

    with open(dst_path, "wb") as f:
        f.write(content)

    url = f"/static/audio/{quote(safe_name)}"
    title = os.path.splitext(safe_name)[0].replace("_", " ").replace("-", " ").strip() or safe_name

    conn = get_db()
    cur = conn.cursor()
    row = cur.execute("SELECT id, title, url FROM tracks WHERE url = ?", (url,)).fetchone()
    if row is None:
        cur.execute("INSERT INTO tracks (title, url) VALUES (?, ?)", (title, url))
        conn.commit()
        track_id = cur.lastrowid
    else:
        track_id = row["id"]
        title = row["title"]
    conn.close()
    return {"id": track_id, "title": title, "url": url}


@app.delete("/api/tracks/{track_id}")
def delete_track(track_id: int):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM tracks WHERE id = ?", (track_id,))
    deleted_count = cur.rowcount
    conn.commit()
    conn.close()
    return {"ok": True, "deleted": deleted_count}


# ==============================================================================
# 8. ROUTES LỊCH SỬ TRÒ CHUYỆN (SQLITE)
# ==============================================================================
@app.get("/api/conversations")
def list_conversations(username: str):
    clean_user = _normalize_name(username)
    if not clean_user:
        return []
    conn = get_db()
    rows = conn.execute(
        """
        SELECT id, username, title, messages_json, updated_at
        FROM conversations
        ORDER BY updated_at DESC
        """
    ).fetchall()
    conn.close()

    result = []
    for r in rows:
        if _normalize_name(r["username"]) != clean_user:
            continue
        try:
            msgs = json.loads(r["messages_json"] or "[]")
        except json.JSONDecodeError:
            msgs = []
        result.append(
            {
                "id": r["id"],
                "title": r["title"],
                "messages": msgs,
                "updated_at": r["updated_at"],
            }
        )
    return result


@app.post("/api/conversations")
def save_conversation(payload: ConversationSavePayload):
    clean_user = re.sub(r"\s+", " ", (payload.username or "").strip())
    if not clean_user:
        raise HTTPException(status_code=400, detail="Chưa đăng nhập tài khoản.")
    clean_title = (payload.title or "Cuộc trò chuyện mới").strip()[:80]
    conn = get_db()
    cur = conn.cursor()
    matched = _find_user_row(cur, clean_user)
    resolved_user = matched["username"] if matched is not None else clean_user
    cur.execute(
        """
        INSERT INTO conversations (id, username, title, messages_json, updated_at)
        VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(id) DO UPDATE SET
            username = excluded.username,
            title = excluded.title,
            messages_json = excluded.messages_json,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            payload.id,
            resolved_user,
            clean_title,
            json.dumps(payload.messages, ensure_ascii=False),
        ),
    )
    conn.commit()
    conn.close()
    return {"ok": True}


@app.delete("/api/conversations/{conv_id}")
def delete_conversation(conv_id: str):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM conversations WHERE id = ?", (conv_id,))
    deleted_count = cur.rowcount
    conn.commit()
    conn.close()
    return {"ok": True, "deleted": deleted_count}


# ==============================================================================
# 9. TRA CỨU WEB & YOUTUBE (DUCKDUCKGO + YOUTUBE OEMBED + ĐỌC TRANG)
# ==============================================================================
SEARCH_TRIGGERS = (
    "tìm kiếm", "tim kiem", "tra cứu", "tra cuu", "tin tức", "tin tuc",
    "mới nhất", "moi nhat", "hôm nay", "hom nay", "giá ", "gia ",
    "youtube", "ytb", "lên mạng", "len mang",
)
URL_REGEX = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def _needs_web_search(prompt: str) -> bool:
    low = f" {prompt.lower()} "
    if URL_REGEX.search(prompt):
        return True
    return any(k in low for k in SEARCH_TRIGGERS)


def _extract_yt_video_id(url: str) -> Optional[str]:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower()
    if "youtu.be" in host:
        vid = parsed.path.strip("/").split("/")[0]
        return vid if len(vid) == 11 else None
    if "youtube.com" in host:
        if parsed.path == "/watch":
            vid = (parse_qs(parsed.query).get("v") or [""])[0]
            return vid if len(vid) == 11 else None
        for prefix in ("/shorts/", "/embed/", "/live/"):
            if parsed.path.startswith(prefix):
                vid = parsed.path[len(prefix) :].split("/")[0]
                return vid if len(vid) == 11 else None
    return None


async def _fetch_page_summary(client: httpx.AsyncClient, url: str) -> str:
    try:
        resp = await client.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
            follow_redirects=True,
            timeout=10.0,
        )
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
        text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))[:1600]
        return f"[{title or url}] {text}"
    except Exception as exc:
        return f"[{url}] Không đọc được trang: {exc}"


async def _ddg_search(client: httpx.AsyncClient, query: str, limit: int = 5) -> List[Dict[str, str]]:
    search_url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    resp = await client.get(
        search_url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
        },
        follow_redirects=True,
        timeout=12.0,
    )
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    results: List[Dict[str, str]] = []

    for item in soup.select(".result"):
        link_el = item.select_one(".result__a")
        snip_el = item.select_one(".result__snippet")
        if not link_el:
            continue
        title = link_el.get_text(" ", strip=True)
        href = link_el.get("href") or ""
        if "uddg=" in href:
            q_part = href.split("uddg=", 1)[1].split("&", 1)[0]
            href = unquote(q_part)
        snippet = snip_el.get_text(" ", strip=True) if snip_el else ""
        if title and href:
            results.append({"title": title, "url": href, "snippet": snippet})
        if len(results) >= limit:
            break
    return results


async def build_web_context(prompt: str) -> str:
    if not _needs_web_search(prompt):
        return ""

    client = get_http_client()
    chunks: List[str] = []

    urls = URL_REGEX.findall(prompt)
    for u in urls[:2]:
        vid = _extract_yt_video_id(u)
        if vid:
            oembed_url = (
                f"https://www.youtube.com/oembed?url="
                f"{quote_plus(f'https://www.youtube.com/watch?v={vid}')}&format=json"
            )
            try:
                r = await client.get(oembed_url, timeout=8.0)
                if r.status_code == 200:
                    meta = r.json()
                    chunks.append(
                        f"YouTube Video ({vid}): Tiêu đề='{meta.get('title', '')}' | "
                        f"Kênh='{meta.get('author_name', '')}'"
                    )
                else:
                    chunks.append(f"YouTube Video ID: {vid} (không lấy được oEmbed).")
            except Exception:
                chunks.append(f"YouTube Video ID: {vid}")
        else:
            chunks.append(await _fetch_page_summary(client, u))

    clean_query = URL_REGEX.sub("", prompt).strip()
    if clean_query:
        low_q = f" {clean_query.lower()} "
        if any(k in low_q for k in ("youtube", "ytb", " yt ")):
            if "site:youtube.com" not in clean_query.lower():
                clean_query = f"site:youtube.com {clean_query}"
        try:
            hits = await _ddg_search(client, clean_query, limit=5)
            for idx, h in enumerate(hits, 1):
                chunks.append(
                    f"{idx}. {h['title']}\n   URL: {h['url']}\n   Tóm tắt: {h['snippet']}"
                )
        except Exception as exc:
            chunks.append(f"[Lỗi tìm kiếm web: {exc}]")

    if not chunks:
        return ""
    return (
        "DỮ LIỆU TRA CỨU TỪ MẠNG (dùng làm căn cứ trả lời thẳng, nêu link nếu có):\n"
        + "\n".join(chunks)
    )


# ==============================================================================
# 10. LỌC CHỐNG LẶP LỊCH SỬ & ROUTE CHAT STREAMING
# ==============================================================================
def _sanitize_history_messages(raw_messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    cleaned: List[Dict[str, str]] = []
    seen_assistant_keys: set[str] = set()

    for m in raw_messages[-10:]:
        role = m.get("role")
        content = m.get("content", "")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        text = content.strip()
        if not text or text == "...":
            continue
        if role == "assistant":
            norm_key = re.sub(r"\W+", " ", text.lower()).strip()[:160]
            if norm_key and norm_key in seen_assistant_keys:
                continue
            if norm_key:
                seen_assistant_keys.add(norm_key)
        cleaned.append({"role": role, "content": text})

    return cleaned


@app.post("/api/chat")
async def chat_stream(payload: ChatPayload):
    user = get_user_snapshot(payload.username)
    model_name = (payload.model or DEFAULT_MODEL).strip()

    last_user_msg = ""
    for msg in reversed(payload.messages):
        if msg.get("role") == "user":
            last_user_msg = (msg.get("content") or "").strip()
            break

    lower_msg = re.sub(r"\s+", " ", last_user_msg.lower())

    if lower_msg.startswith("/banned"):
        result = execute_ban_command(user["username"], last_user_msg)
        return JSONResponse(result)

    if lower_msg.startswith("/unban"):
        result = execute_unban_command(user["username"], last_user_msg)
        return JSONResponse(result)

    if lower_msg in ("/banlist", "/ban list"):
        result = execute_banlist_command(user["username"])
        return JSONResponse(result)

    if lower_msg.startswith("/ogive"):
        result = execute_ogive_transfer(user["username"], last_user_msg)
        return JSONResponse(result)

    if user["role"] != "admin":
        if user["credits"] < MESSAGE_COST:
            raise HTTPException(
                status_code=402,
                detail=f"Không đủ credits (cần {MESSAGE_COST} credits mỗi tin nhắn).",
            )
        conn = get_db()
        cur = conn.cursor()
        cur.execute(
            "UPDATE users SET credits = credits - ? WHERE username = ?",
            (MESSAGE_COST, user["username"]),
        )
        conn.commit()
        conn.close()

    web_ctx = await build_web_context(last_user_msg)

    formatted_messages: List[Dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT}
    ]
    if web_ctx:
        formatted_messages.append({"role": "system", "content": web_ctx})
    formatted_messages.extend(_sanitize_history_messages(payload.messages))

    ollama_payload: Dict[str, Any] = {
        "model": model_name,
        "messages": formatted_messages,
        "stream": True,
        "think": False,
        "keep_alive": "60m",
        "options": {
            "num_ctx": DEFAULT_NUM_CTX,
            "num_predict": DEFAULT_NUM_PREDICT,
            "temperature": 0.45,
            "repeat_penalty": 1.25,
        },
    }

    async def event_generator():
        try:
            client = get_http_client()
            async with client.stream(
                "POST", f"{OLLAMA_BASE_URL}/api/chat", json=ollama_payload
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                        piece = chunk.get("message", {}).get("content", "")
                        if piece:
                            yield piece
                    except json.JSONDecodeError:
                        continue
        except Exception as exc:
            yield f"\n\n[Lỗi kết nối Ollama tại {OLLAMA_BASE_URL}: {exc}]"

    return StreamingResponse(
        event_generator(),
        media_type="text/plain; charset=utf-8",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-cache"},
    )