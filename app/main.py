import os
import re
import sqlite3
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from groq import AsyncGroq
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.getenv("DB_PATH", str(DATA_DIR / "wxs_gpt.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

ADMIN_SECRET = os.getenv("ADMIN_SECRET", "1211842015").strip()
DEFAULT_ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123").strip()

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL_MAP = {
    "wormgpt-fast": os.getenv("GROQ_MODEL_FAST", "openai/gpt-oss-20b"),
    "wormgpt-pro": os.getenv("GROQ_MODEL_PRO", "openai/gpt-oss-120b"),
    "wormgpt-deep": os.getenv("GROQ_MODEL_DEEP", "openai/gpt-oss-120b"),
}

OLLAMA_URL = os.getenv("OLLAMA_URL", "").strip().rstrip("/")
OLLAMA_MODEL_MAP = {
    "wormgpt-fast": os.getenv("OLLAMA_MODEL_FAST", "llama3.2"),
    "wormgpt-pro": os.getenv("OLLAMA_MODEL_PRO", "llama3.2"),
    "wormgpt-deep": os.getenv("OLLAMA_MODEL_DEEP", "llama3.2"),
}

SUPPORTED_MODELS = set(GROQ_MODEL_MAP.keys()) | set(OLLAMA_MODEL_MAP.keys())
groq_client = AsyncGroq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

app = FastAPI(title="WXS-GPT")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for static_candidate in [
    BASE_DIR / "frontend" / "static",
    BASE_DIR / "static",
    BASE_DIR / "app" / "static",
]:
    if static_candidate.exists():
        app.mount("/static", StaticFiles(directory=str(static_candidate)), name="static")
        break


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    return conn


def row_get(row: sqlite3.Row, key: str, default=None):
    try:
        return row[key]
    except (KeyError, IndexError):
        return default


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_users_columns(conn: sqlite3.Connection) -> None:
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(users)").fetchall()
    }
    migrations = {
        "role": "ALTER TABLE users ADD COLUMN role TEXT NOT NULL DEFAULT 'user'",
        "credits": "ALTER TABLE users ADD COLUMN credits INTEGER NOT NULL DEFAULT 500",
        "token": "ALTER TABLE users ADD COLUMN token TEXT",
        "banned_until": "ALTER TABLE users ADD COLUMN banned_until TEXT",
        "ban_reason": "ALTER TABLE users ADD COLUMN ban_reason TEXT",
        "created_at": "ALTER TABLE users ADD COLUMN created_at TEXT NOT NULL DEFAULT ''",
    }
    for col_name, sql in migrations.items():
        if col_name not in cols:
            conn.execute(sql)


def ensure_conversations_columns(conn: sqlite3.Connection) -> None:
    cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(conversations)").fetchall()
    }
    migrations = {
        "updated_at": "ALTER TABLE conversations ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''",
        "created_at": "ALTER TABLE conversations ADD COLUMN created_at TEXT NOT NULL DEFAULT ''",
    }
    for col_name, sql in migrations.items():
        if col_name not in cols:
            conn.execute(sql)


def init_db() -> None:
    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                credits INTEGER NOT NULL DEFAULT 500,
                token TEXT UNIQUE,
                banned_until TEXT,
                ban_reason TEXT,
                created_at TEXT NOT NULL
            )
            """
        )
        ensure_users_columns(conn)

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                model TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT ''
            )
            """
        )
        ensure_conversations_columns(conn)

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )

        admin = conn.execute(
            "SELECT id FROM users WHERE lower(username) = lower(?)",
            ("admin-woxiangsi",),
        ).fetchone()
        if not admin:
            admin_token = secrets.token_hex(24)
            ts = now_iso()
            conn.execute(
                """
                INSERT INTO users (username, password_hash, role, credits, token, created_at)
                VALUES (?, ?, 'admin', 500, ?, ?)
                """,
                ("ADMIN-WOXIANGSI", DEFAULT_ADMIN_PASSWORD, admin_token, ts),
            )
        else:
            conn.execute(
                "UPDATE users SET role = 'admin' WHERE id = ?",
                (admin["id"],),
            )
        conn.commit()


init_db()


class LoginRequest(BaseModel):
    username: str
    password: str


class RegisterRequest(BaseModel):
    username: str
    password: str
    secret_code: Optional[str] = ""


class ChatRequest(BaseModel):
    message: str
    model: str = "wormgpt-pro"
    conversation_id: Optional[int] = None


def normalize_handle(raw_name: str) -> str:
    cleaned = raw_name.strip().lstrip("@")
    return re.sub(r"[^a-zA-Z0-9_.-]", "", cleaned)


def parse_duration_to_iso(duration_str: str) -> tuple[Optional[str], str]:
    s = duration_str.strip().lower()
    if s in ("perm", "permanent", "forever", "vinhvien", "0"):
        return None, "Vĩnh viễn"
    m = re.fullmatch(r"(\d+)\s*(s|m|h|d|w)", s)
    if not m:
        return None, ""
    val = int(m.group(1))
    unit = m.group(2)
    delta_map = {
        "s": timedelta(seconds=val),
        "m": timedelta(minutes=val),
        "h": timedelta(hours=val),
        "d": timedelta(days=val),
        "w": timedelta(weeks=val),
    }
    until_dt = datetime.now(timezone.utc) + delta_map[unit]
    return until_dt.isoformat(), duration_str


def parse_iso_utc(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def is_user_banned(row: sqlite3.Row) -> tuple[bool, str]:
    banned_until = row_get(row, "banned_until")
    ban_reason = row_get(row, "ban_reason") or ""
    if not banned_until and not ban_reason:
        return False, ""
    until_dt = parse_iso_utc(banned_until)
    if until_dt and datetime.now(timezone.utc) >= until_dt:
        return False, ""
    return True, ban_reason or "Vi phạm quy định"


def format_ban_detail(user: sqlite3.Row, reason: str) -> str:
    raw_until = row_get(user, "banned_until")
    dt = parse_iso_utc(raw_until)
    if dt:
        until_txt = dt.strftime("%Y-%m-%d %H:%M:%S UTC")
    elif raw_until:
        until_txt = str(raw_until)
    else:
        until_txt = "Vĩnh viễn"
    return f"Tài khoản @{user['username']} đã bị cấm (Hết hạn: {until_txt}). Lý do: {reason}"


def get_current_user(authorization: Optional[str]) -> sqlite3.Row:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Chưa đăng nhập")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="Token không hợp lệ")
    with get_db() as conn:
        ensure_users_columns(conn)
        user = conn.execute("SELECT * FROM users WHERE token = ?", (token,)).fetchone()
        if not user:
            raise HTTPException(status_code=401, detail="Phiên đăng nhập đã hết hạn")
        banned, reason = is_user_banned(user)
        if banned:
            raise HTTPException(status_code=403, detail=format_ban_detail(user, reason))
        if row_get(user, "banned_until") and not banned:
            conn.execute(
                "UPDATE users SET banned_until = NULL, ban_reason = NULL WHERE id = ?",
                (user["id"],),
            )
            conn.commit()
            user = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        return user


def serialize_user(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row_get(row, "role", "user"),
        "credits": int(row_get(row, "credits", 0) or 0),
        "token": row_get(row, "token"),
    }


def format_banlist_table(rows: list[sqlite3.Row]) -> str:
    active_bans = []
    for r in rows:
        banned, reason = is_user_banned(r)
        if banned:
            until_display = "Vĩnh viễn"
            raw_until = row_get(r, "banned_until")
            dt = parse_iso_utc(raw_until)
            if dt:
                until_display = dt.strftime("%Y-%m-%d %H:%M UTC")
            elif raw_until:
                until_display = str(raw_until)
            active_bans.append((r["username"], until_display, reason))

    if not active_bans:
        return "Hiện không có người dùng nào đang bị cấm."

    lines = [
        "| Username | Hết hạn / Thời lượng | Lý do |",
        "| --- | --- | --- |",
    ]
    for uname, until_disp, reason in active_bans:
        safe_reason = str(reason).replace("|", "/")
        lines.append(f"| @{uname} | {until_disp} | {safe_reason} |")
    return "\n".join(lines)


def build_system_prompt(model_key: str) -> str:
    if model_key == "wormgpt-deep":
        return (
            "Bạn là WXS-GPT ở chế độ Deep. Phân tích kỹ, có cấu trúc rõ ràng, "
            "giải thích sâu và trả lời bằng tiếng Việt trừ khi người dùng yêu cầu ngôn ngữ khác."
        )
    if model_key == "wormgpt-fast":
        return "Bạn là WXS-GPT ở chế độ Fast. Trả lời ngắn gọn, trực diện và chính xác."
    return "Bạn là WXS-GPT. Trả lời rõ ràng, mạch lạc và hữu ích."


async def generate_chat_reply(prompt: str, model_key: str, history: Optional[list[dict]] = None) -> str:
    system_prompt = build_system_prompt(model_key)
    messages = [{"role": "system", "content": system_prompt}]
    if history:
        messages.extend(history[-12:])
    messages.append({"role": "user", "content": prompt})

    groq_error: Optional[Exception] = None
    if groq_client is not None:
        primary_model = GROQ_MODEL_MAP.get(model_key, "openai/gpt-oss-120b")
        effort = (
            "high"
            if model_key == "wormgpt-deep"
            else ("medium" if model_key == "wormgpt-pro" else "low")
        )
        for candidate_model in dict.fromkeys([primary_model, "openai/gpt-oss-20b"]):
            try:
                kwargs = {
                    "model": candidate_model,
                    "messages": messages,
                    "temperature": 1 if candidate_model.startswith("openai/gpt-oss-") else 0.7,
                    "max_completion_tokens": 2048,
                    "top_p": 1,
                    "stream": False,
                }
                if candidate_model.startswith("openai/gpt-oss-"):
                    kwargs["reasoning_effort"] = effort
                completion = await groq_client.chat.completions.create(**kwargs)
                content = (completion.choices[0].message.content or "").strip()
                if content:
                    return content
            except Exception as exc:
                groq_error = exc

    if OLLAMA_URL:
        model_name = OLLAMA_MODEL_MAP.get(model_key, "llama3.2")
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{OLLAMA_URL}/api/chat",
                    json={
                        "model": model_name,
                        "messages": messages,
                        "stream": False,
                    },
                )
                if resp.status_code < 400:
                    data = resp.json()
                    msg = (data.get("message") or {}).get("content")
                    if msg and str(msg).strip():
                        return str(msg).strip()
        except Exception:
            pass

    if groq_error is not None:
        return f"**[WXS-GPT · Groq Error]** `{groq_error}`"

    return (
        f"**[WXS-GPT · {model_key}]**\n\n"
        f"Chưa cấu hình `GROQ_API_KEY` (hoặc `OLLAMA_URL`), đang ở chế độ fallback."
    )


@app.get("/health")
def health_check():
    return {"status": "ok"}


@app.get("/")
def serve_index():
    candidates = [
        BASE_DIR / "templates" / "index.html",
        BASE_DIR / "frontend" / "index.html",
        BASE_DIR / "index.html",
    ]
    for index_file in candidates:
        if index_file.exists():
            return FileResponse(str(index_file))
    raise HTTPException(status_code=404, detail="Không tìm thấy index.html")


@app.post("/api/register")
def register(req: RegisterRequest):
    username = req.username.strip()
    if len(username) < 3 or len(req.password) < 3:
        raise HTTPException(status_code=400, detail="Tên tài khoản và mật khẩu tối thiểu 3 ký tự")

    secret_input = (req.secret_code or "").strip()
    if secret_input and secret_input != ADMIN_SECRET:
        raise HTTPException(status_code=403, detail="Mã Secret Code không chính xác")

    is_admin = bool(secret_input) and (secret_input == ADMIN_SECRET)
    role = "admin" if is_admin else "user"
    initial_credits = 500 if is_admin else 200

    with get_db() as conn:
        ensure_users_columns(conn)
        exists = conn.execute(
            "SELECT id FROM users WHERE lower(username) = lower(?)", (username,)
        ).fetchone()
        if exists:
            raise HTTPException(status_code=409, detail="Tên tài khoản đã tồn tại")
        token = secrets.token_hex(24)
        conn.execute(
            """
            INSERT INTO users (username, password_hash, role, credits, token, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (username, req.password, role, initial_credits, token, now_iso()),
        )
        conn.commit()
        user = conn.execute(
            "SELECT * FROM users WHERE lower(username) = lower(?)", (username,)
        ).fetchone()
        return {"user": serialize_user(user)}


@app.post("/api/login")
def login(req: LoginRequest):
    username = req.username.strip()
    with get_db() as conn:
        ensure_users_columns(conn)
        user = conn.execute(
            "SELECT * FROM users WHERE lower(username) = lower(?)", (username,)
        ).fetchone()
        if not user or user["password_hash"] != req.password:
            raise HTTPException(status_code=401, detail="Sai tên tài khoản hoặc mật khẩu")
        banned, reason = is_user_banned(user)
        if banned:
            raise HTTPException(status_code=403, detail=format_ban_detail(user, reason))
        token = row_get(user, "token") or secrets.token_hex(24)
        conn.execute("UPDATE users SET token = ? WHERE id = ?", (token, user["id"]))
        conn.commit()
        user = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        return {"user": serialize_user(user)}


@app.get("/api/me")
def me(authorization: Optional[str] = Header(default=None)):
    user = get_current_user(authorization)
    return {"user": serialize_user(user)}


@app.get("/api/conversations")
def list_conversations(authorization: Optional[str] = Header(default=None)):
    user = get_current_user(authorization)
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, title, model, created_at FROM conversations WHERE user_id = ? ORDER BY id DESC",
            (user["id"],),
        ).fetchall()
        return {"conversations": [dict(r) for r in rows]}


@app.get("/api/conversations/{conv_id}/messages")
def get_messages(conv_id: int, authorization: Optional[str] = Header(default=None)):
    user = get_current_user(authorization)
    with get_db() as conn:
        conv = conn.execute(
            "SELECT * FROM conversations WHERE id = ? AND user_id = ?",
            (conv_id, user["id"]),
        ).fetchone()
        if not conv:
            raise HTTPException(status_code=404, detail="Không tìm thấy cuộc trò chuyện")
        msgs = conn.execute(
            "SELECT id, role, content, created_at FROM messages WHERE conversation_id = ? ORDER BY id ASC",
            (conv_id,),
        ).fetchall()
        return {"conversation": dict(conv), "messages": [dict(m) for m in msgs]}


@app.post("/api/chat")
async def chat(req: ChatRequest, authorization: Optional[str] = Header(default=None)):
    user = get_current_user(authorization)
    raw_msg = req.message.strip()
    if not raw_msg:
        raise HTTPException(status_code=400, detail="Tin nhắn không được để trống")

    model_key = req.model if req.model in SUPPORTED_MODELS else "wormgpt-pro"
    ts = now_iso()
    user_role = row_get(user, "role", "user")
    user_credits = int(row_get(user, "credits", 0) or 0)
    is_slash_cmd = raw_msg.startswith("/")

    history: list[dict] = []
    if not is_slash_cmd:
        cost = 5 if model_key in ("wormgpt-pro", "wormgpt-deep") else 2
        if user_role != "admin" and user_credits < cost:
            raise HTTPException(status_code=402, detail="Không đủ credits để gửi tin nhắn")

        if req.conversation_id is not None:
            with get_db() as conn:
                conv_rows = conn.execute(
                    """
                    SELECT role, content FROM messages
                    WHERE conversation_id = ?
                    ORDER BY id DESC LIMIT 12
                    """,
                    (req.conversation_id,),
                ).fetchall()
                history = [
                    {"role": r["role"], "content": r["content"]}
                    for r in reversed(conv_rows)
                    if r["role"] in ("user", "assistant")
                ]

        reply_text = await generate_chat_reply(raw_msg, model_key, history=history)

    try:
        with get_db() as conn:
            ensure_users_columns(conn)
            ensure_conversations_columns(conn)

            conv_id = req.conversation_id
            if conv_id is not None:
                existing_conv = conn.execute(
                    "SELECT id FROM conversations WHERE id = ? AND user_id = ?",
                    (conv_id, user["id"]),
                ).fetchone()
                if not existing_conv:
                    conv_id = None

            if not conv_id:
                title = raw_msg[:36] + ("..." if len(raw_msg) > 36 else "")
                cur = conn.execute(
                    """
                    INSERT INTO conversations (user_id, title, model, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (user["id"], title, model_key, ts, ts),
                )
                conv_id = cur.lastrowid
            else:
                conn.execute(
                    "UPDATE conversations SET updated_at = ? WHERE id = ?",
                    (ts, conv_id),
                )

            conn.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
                (conv_id, raw_msg, ts),
            )

            if is_slash_cmd:
                parts = raw_msg.split()
                cmd = parts[0].lower()

                if cmd == "/banlist":
                    rows = conn.execute("SELECT * FROM users ORDER BY username ASC").fetchall()
                    reply_text = format_banlist_table(rows)

                elif cmd == "/banned":
                    if user_role != "admin":
                        reply_text = "Chỉ tài khoản ADMIN mới có quyền dùng lệnh `/banned`."
                    elif len(parts) < 3:
                        reply_text = "Cú pháp đúng: `/banned @user 7d lý do`"
                    else:
                        target_name = normalize_handle(parts[1])
                        duration_raw = parts[2]
                        reason = " ".join(parts[3:]).strip() or "Vi phạm quy định"
                        until_iso, duration_label = parse_duration_to_iso(duration_raw)
                        if not duration_label:
                            reply_text = (
                                "Thời lượng không hợp lệ. Dùng dạng `10m`, `2h`, `7d`, `2w` hoặc `perm`."
                            )
                        else:
                            target = conn.execute(
                                "SELECT * FROM users WHERE lower(username) = lower(?)",
                                (target_name,),
                            ).fetchone()
                            if not target:
                                reply_text = f"Không tìm thấy người dùng `@{target_name}`."
                            elif row_get(target, "role", "user") == "admin":
                                reply_text = "Không thể cấm tài khoản ADMIN."
                            else:
                                conn.execute(
                                    "UPDATE users SET banned_until = ?, ban_reason = ? WHERE id = ?",
                                    (until_iso, reason, target["id"]),
                                )
                                reply_text = (
                                    f"Đã cấm `@{target['username']}` ({duration_label}). Lý do: {reason}"
                                )

                elif cmd == "/unban":
                    if user_role != "admin":
                        reply_text = "Chỉ tài khoản ADMIN mới có quyền dùng lệnh `/unban`."
                    elif len(parts) < 2:
                        reply_text = "Cú pháp đúng: `/unban @user`"
                    else:
                        target_name = normalize_handle(parts[1])
                        target = conn.execute(
                            "SELECT * FROM users WHERE lower(username) = lower(?)",
                            (target_name,),
                        ).fetchone()
                        if not target:
                            reply_text = f"Không tìm thấy người dùng `@{target_name}`."
                        else:
                            conn.execute(
                                "UPDATE users SET banned_until = NULL, ban_reason = NULL WHERE id = ?",
                                (target["id"],),
                            )
                            reply_text = f"Đã gỡ cấm cho `@{target['username']}`."

                elif cmd == "/ogive":
                    if user_role != "admin":
                        reply_text = "Chỉ tài khoản ADMIN mới có quyền dùng lệnh `/ogive`."
                    elif len(parts) < 3:
                        reply_text = "Cú pháp đúng: `/ogive @user 500`"
                    else:
                        raw_target = parts[1].strip()
                        if raw_target.lower() in ("@me", "me"):
                            target = conn.execute(
                                "SELECT * FROM users WHERE id = ?",
                                (user["id"],),
                            ).fetchone()
                        else:
                            target_name = normalize_handle(raw_target)
                            target = conn.execute(
                                "SELECT * FROM users WHERE lower(username) = lower(?)",
                                (target_name,),
                            ).fetchone()

                        try:
                            amount = int(parts[2])
                        except ValueError:
                            amount = 0

                        if not target:
                            reply_text = f"Không tìm thấy người dùng `{raw_target}`."
                        elif amount == 0:
                            reply_text = "Số credits cộng/trừ phải là số nguyên khác 0."
                        else:
                            current_target_credits = int(row_get(target, "credits", 0) or 0)
                            new_cred = max(0, current_target_credits + amount)
                            conn.execute(
                                "UPDATE users SET credits = ? WHERE id = ?",
                                (new_cred, target["id"]),
                            )
                            reply_text = (
                                f"Đã cập nhật credits cho `@{target['username']}`: "
                                f"{'+' if amount > 0 else ''}{amount} -> **{new_cred}** credits."
                            )
                else:
                    reply_text = (
                        f"Không nhận diện được lệnh `{cmd}`. "
                        f"Các lệnh hỗ trợ: `/banlist`, `/banned @user 7d lý do`, `/unban @user`, `/ogive @user 500`."
                    )
            else:
                cost = 5 if model_key in ("wormgpt-pro", "wormgpt-deep") else 2
                if user_role != "admin":
                    credits_after = max(0, user_credits - cost)
                    conn.execute(
                        "UPDATE users SET credits = ? WHERE id = ?",
                        (credits_after, user["id"]),
                    )

            conn.execute(
                "INSERT INTO messages (conversation_id, role, content, created_at) VALUES (?, 'assistant', ?, ?)",
                (conv_id, reply_text, now_iso()),
            )
            conn.commit()

            refreshed = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
            return {
                "conversation_id": conv_id,
                "reply": reply_text,
                "user": serialize_user(refreshed),
            }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Lỗi xử lý lệnh/tin nhắn: {exc}")


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=False)