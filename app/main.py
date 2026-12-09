import os
import re
import json
import time
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from fastapi import FastAPI, HTTPException, Request, UploadFile, File
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# =====================================================================
# CẤU HÌNH HỆ THỐNG WXS-GPT
# =====================================================================
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("WXS_DATA_DIR", str(BASE_DIR / "data")))
DATA_DIR.mkdir(parents=True, exist_ok=True)

TRACKS_DIR = Path(os.getenv("WXS_TRACKS_DIR", str(BASE_DIR / "tracks")))
TRACKS_DIR.mkdir(parents=True, exist_ok=True)

USERS_FILE = DATA_DIR / "users.json"
BANS_FILE = DATA_DIR / "bans.json"
CHATS_FILE = DATA_DIR / "chats.json"

ADMIN_SECRET_CODE = os.getenv("WXS_ADMIN_CODE", "1211842015")
PRO_MULTIPLIER = 10
INITIAL_CREDITS = 500
DEFAULT_MODEL = "wormgpt-pro"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.1:8b")

VN_TZ = timezone(timedelta(hours=7))

app = FastAPI(title="WXS-GPT Backend")

for folder_name, mount_path in [
    ("frontend", "/frontend"),
    ("static", "/static"),
    ("tracks", "/tracks"),
]:
    target = BASE_DIR / folder_name if folder_name != "tracks" else TRACKS_DIR
    if target.exists():
        app.mount(mount_path, StaticFiles(directory=str(target)), name=folder_name)


# =====================================================================
# TIỆN ÍCH ĐỌC / GHI DỮ LIỆU JSON AN TOÀN
# =====================================================================
def _now_dt() -> datetime:
    return datetime.now(VN_TZ)


def _now_iso() -> str:
    return _now_dt().isoformat()


def _format_vn_datetime(dt: datetime) -> str:
    return dt.astimezone(VN_TZ).strftime("%d/%m/%Y %H:%M:%S")


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        raw = path.read_text(encoding="utf-8").strip()
        if not raw:
            return default
        return json.loads(raw)
    except Exception:
        return default


def _save_json(path: Path, data: Any) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_path.replace(path)


def _load_users() -> Dict[str, Dict[str, Any]]:
    data = _load_json(USERS_FILE, {})
    return data if isinstance(data, dict) else {}


def _save_users(users: Dict[str, Dict[str, Any]]) -> None:
    _save_json(USERS_FILE, users)


def _load_bans() -> Dict[str, Dict[str, Any]]:
    data = _load_json(BANS_FILE, {})
    return data if isinstance(data, dict) else {}


def _save_bans(bans: Dict[str, Dict[str, Any]]) -> None:
    _save_json(BANS_FILE, bans)


def _load_chats() -> Dict[str, Any]:
    data = _load_json(CHATS_FILE, {})
    return data if isinstance(data, dict) else {}


def _save_chats(chats: Dict[str, Any]) -> None:
    _save_json(CHATS_FILE, chats)


def _normalize_username(username: str) -> str:
    cleaned = (username or "").strip().lstrip("@").lower()
    return re.sub(r"[^a-z0-9_.-]", "", cleaned)


# =====================================================================
# QUẢN LÝ TÀI KHOẢN & TỰ KHÔI PHỤC ADMIN
# =====================================================================
def _get_or_create_user(
    username: str,
    password: str = "",
    code_secret: str = "",
    create_if_missing: bool = False,
) -> Dict[str, Any]:
    clean = _normalize_username(username)
    if not clean:
        raise HTTPException(status_code=400, detail="Tên tài khoản không hợp lệ.")

    is_admin_secret = (code_secret or "").strip() == ADMIN_SECRET_CODE
    users = _load_users()
    existing = users.get(clean)

    if existing is not None:
        if existing.get("password") and password and existing.get("password") != password and not is_admin_secret:
            raise HTTPException(status_code=401, detail="Mật khẩu không chính xác.")
        if password:
            existing["password"] = password
        if is_admin_secret:
            existing["role"] = "admin"
            if int(existing.get("credits", 0)) < INITIAL_CREDITS:
                existing["credits"] = INITIAL_CREDITS
        users[clean] = existing
        _save_users(users)
        return existing

    # Nếu chưa tồn tại trên server:
    # - Cho phép tạo mới nếu bấm Đăng kí (create_if_missing=True)
    # - Hoặc tự khôi phục nếu đăng nhập bằng đúng ADMIN_SECRET_CODE (sau khi Render reset ổ đĩa)
    if not create_if_missing and not is_admin_secret:
        raise HTTPException(status_code=404, detail="Tài khoản chưa tồn tại. Vui lòng bấm Đăng kí.")

    role = "admin" if is_admin_secret else "user"
    user = {
        "username": clean,
        "password": password or "",
        "role": role,
        "credits": INITIAL_CREDITS,
        "created_at": _now_iso(),
    }
    users[clean] = user
    _save_users(users)
    return user


# =====================================================================
# HỆ THỐNG BAN / UNBAN / BANLIST & BẢNG BAN CHUẨN
# =====================================================================
DURATION_PATTERN = re.compile(
    r"^(\d+)\s*(s|sec|secs|second|seconds|giay|giây|"
    r"m|min|mins|minute|minutes|phut|phút|"
    r"h|hr|hrs|hour|hours|gio|giờ|"
    r"d|day|days|ngay|ngày|"
    r"w|wk|wks|week|weeks|tuan|tuần|"
    r"mo|month|months|thang|tháng|"
    r"y|yr|yrs|year|years|nam|năm)$",
    re.IGNORECASE,
)


def _parse_duration(token: str) -> Optional[timedelta]:
    match = DURATION_PATTERN.match((token or "").strip())
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2).lower()
    if amount <= 0:
        return None

    if unit in {"s", "sec", "secs", "second", "seconds", "giay", "giây"}:
        return timedelta(seconds=amount)
    if unit in {"m", "min", "mins", "minute", "minutes", "phut", "phút"}:
        return timedelta(minutes=amount)
    if unit in {"h", "hr", "hrs", "hour", "hours", "gio", "giờ"}:
        return timedelta(hours=amount)
    if unit in {"d", "day", "days", "ngay", "ngày"}:
        return timedelta(days=amount)
    if unit in {"w", "wk", "wks", "week", "weeks", "tuan", "tuần"}:
        return timedelta(weeks=amount)
    if unit in {"mo", "month", "months", "thang", "tháng"}:
        return timedelta(days=amount * 30)
    if unit in {"y", "yr", "yrs", "year", "years", "nam", "năm"}:
        return timedelta(days=amount * 365)
    return None


def _cleanup_expired_bans(bans: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    now = _now_dt()
    active: Dict[str, Dict[str, Any]] = {}
    for key, item in bans.items():
        expires_raw = item.get("expires_at")
        if not expires_raw:
            active[key] = item
            continue
        try:
            exp_dt = datetime.fromisoformat(expires_raw)
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=VN_TZ)
            if exp_dt > now:
                active[key] = item
        except Exception:
            active[key] = item
    return active


def _get_active_ban(username: str) -> Optional[Dict[str, Any]]:
    clean = _normalize_username(username)
    if not clean:
        return None
    bans = _load_bans()
    cleaned_bans = _cleanup_expired_bans(bans)
    if len(cleaned_bans) != len(bans):
        _save_bans(cleaned_bans)
    return cleaned_bans.get(clean)


def _format_ban_table(bans: Dict[str, Dict[str, Any]]) -> str:
    if not bans:
        return "📋 **BẢNG DANH SÁCH BAN**\n\nHiện không có người dùng nào đang bị ban."

    lines = [
        "📋 **BẢNG DANH SÁCH BAN**",
        "",
        "| Tên người dùng | Thời gian | Lý do |",
        "| :--- | :--- | :--- |",
    ]
    for _, entry in bans.items():
        uname = f"@{entry.get('username', 'unknown')}"
        duration_label = entry.get("duration_label", "Vĩnh viễn")
        until_str = entry.get("until_display", "Không giới hạn")
        reason = (entry.get("reason") or "Vi phạm quy định").replace("|", "/")
        time_cell = f"{duration_label} (đến {until_str})" if until_str != "Không giới hạn" else duration_label
        lines.append(f"| {uname} | {time_cell} | {reason} |")

    return "\n".join(lines)


def _handle_admin_command(message: str, actor_username: str) -> Optional[str]:
    text = (message or "").strip()
    if not text.startswith("/"):
        return None

    parts = text.split()
    cmd = parts[0].lower()

    if cmd in {"/banlist", "/banboard"}:
        bans = _cleanup_expired_bans(_load_bans())
        _save_bans(bans)
        return _format_ban_table(bans)

    actor = _get_or_create_user(actor_username, create_if_missing=False) if actor_username else None
    if not actor or actor.get("role") != "admin":
        return "⛔ Chỉ tài khoản **ADMIN** mới có quyền sử dụng lệnh quản trị này."

    if cmd == "/banned":
        if len(parts) < 2:
            return "⚠️ Cú pháp: `/banned @username [thời_lượng] [lý_do]` (VD: `/banned @spammer 7d Gửi link rác`)."

        target = _normalize_username(parts[1])
        if not target:
            return "⚠️ Tên người dùng không hợp lệ."

        delta: Optional[timedelta] = None
        duration_label = "Vĩnh viễn"
        reason_tokens: List[str] = []

        if len(parts) >= 3:
            parsed = _parse_duration(parts[2])
            if parsed is not None:
                delta = parsed
                duration_label = parts[2]
                reason_tokens = parts[3:]
            else:
                reason_tokens = parts[2:]

        reason = " ".join(reason_tokens).strip() or "Vi phạm quy định hệ thống"
        now = _now_dt()
        expires_at = (now + delta).isoformat() if delta else None
        until_display = _format_vn_datetime(now + delta) if delta else "Không giới hạn"

        bans = _cleanup_expired_bans(_load_bans())
        bans[target] = {
            "username": target,
            "banned_by": actor.get("username"),
            "banned_at": now.isoformat(),
            "expires_at": expires_at,
            "duration_label": duration_label,
            "until_display": until_display,
            "reason": reason,
        }
        _save_bans(bans)
        return f"✅ Đã ban **@{target}** ({duration_label}).\n\n{_format_ban_table(bans)}"

    if cmd == "/unban":
        if len(parts) < 2:
            return "⚠️ Cú pháp: `/unban @username`."
        target = _normalize_username(parts[1])
        bans = _cleanup_expired_bans(_load_bans())
        if target in bans:
            del bans[target]
            _save_bans(bans)
            return f"✅ Đã gỡ ban cho **@{target}**.\n\n{_format_ban_table(bans)}"
        return f"ℹ️ **@{target}** hiện không có trong danh sách ban."

    if cmd == "/ogive":
        if len(parts) < 3:
            return "⚠️ Cú pháp: `/ogive @username <số_credits>` (hoặc `/ogive @me <số_credits>`)."
        raw_target = parts[1].strip()
        target = actor.get("username", "") if raw_target.lower() == "@me" else _normalize_username(raw_target)
        try:
            amount = int(parts[2])
        except ValueError:
            return "⚠️ Số credits phải là số nguyên."

        users = _load_users()
        if target not in users:
            return f"⚠️ Không tìm thấy tài khoản **@{target}** trên hệ thống."
        users[target]["credits"] = int(users[target].get("credits", 0)) + amount
        _save_users(users)
        return f"✅ Đã cấp **{amount:+,} credits** cho **@{target}** (Tổng hiện tại: **{users[target]['credits']}**)."

    return None


# =====================================================================
# SCHEMA REQUEST CHO API
# =====================================================================
class AuthRequest(BaseModel):
    username: str
    password: str = ""
    code_secret: str = ""


class ChatRequest(BaseModel):
    message: str
    model: str = DEFAULT_MODEL
    username: str = ""
    deep_reasoning: bool = True
    conversation_id: Optional[str] = None


# =====================================================================
# CÁC ROUTE GIAO DIỆN & TÀI KHOẢN
# =====================================================================
def _resolve_html_template() -> Optional[Path]:
    candidates = [
        BASE_DIR / "templates" / "index.html",
        BASE_DIR / "frontend" / "index.html",
        BASE_DIR / "index.html",
    ]
    for path in candidates:
        if path.exists():
            return path
    return None


@app.get("/", response_class=HTMLResponse)
@app.get("/app", response_class=HTMLResponse)
async def serve_app() -> HTMLResponse:
    html_path = _resolve_html_template()
    if not html_path:
        return HTMLResponse("<h1>WXS-GPT Backend Running</h1>", status_code=200)
    return HTMLResponse(html_path.read_text(encoding="utf-8"), status_code=200)


@app.get("/health")
async def health_check() -> Dict[str, Any]:
    return {
        "status": "ok",
        "pro_multiplier": PRO_MULTIPLIER,
        "data_dir": str(DATA_DIR),
        "timestamp": _now_iso(),
    }


@app.post("/api/auth/register")
async def api_register(payload: AuthRequest) -> Dict[str, Any]:
    user = _get_or_create_user(
        username=payload.username,
        password=payload.password,
        code_secret=payload.code_secret,
        create_if_missing=True,
    )
    return {"ok": True, "user": {k: v for k, v in user.items() if k != "password"}}


@app.post("/api/auth/login")
async def api_login(payload: AuthRequest) -> Dict[str, Any]:
    user = _get_or_create_user(
        username=payload.username,
        password=payload.password,
        code_secret=payload.code_secret,
        create_if_missing=False,
    )
    active_ban = _get_active_ban(user["username"])
    if active_ban:
        return {
            "ok": False,
            "banned": True,
            "ban": active_ban,
            "detail": f"Tài khoản @{user['username']} đang bị ban: {active_ban.get('reason')}",
        }
    return {"ok": True, "user": {k: v for k, v in user.items() if k != "password"}}


@app.get("/api/bans")
async def api_bans() -> Dict[str, Any]:
    bans = _cleanup_expired_bans(_load_bans())
    _save_bans(bans)
    return {"ok": True, "bans": list(bans.values()), "table": _format_ban_table(bans)}


@app.get("/api/tracks")
async def api_tracks() -> Dict[str, Any]:
    files = []
    for p in sorted(TRACKS_DIR.iterdir()):
        if p.is_file() and p.suffix.lower() in {".mp3", ".wav", ".ogg", ".m4a", ".flac"}:
            files.append({"name": p.name, "url": f"/tracks/{p.name}"})
    return {"ok": True, "tracks": files}


@app.post("/api/tracks/upload")
async def api_upload_track(file: UploadFile = File(...)) -> Dict[str, Any]:
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", file.filename or "track.mp3")
    dest = TRACKS_DIR / safe_name
    content = await file.read()
    dest.write_bytes(content)
    return {"ok": True, "name": safe_name, "url": f"/tracks/{safe_name}"}


# =====================================================================
# XỬ LÝ CHAT & STREAMING (HỖ TRỢ WORMGPT-PRO DEEP 10X)
# =====================================================================
async def _generate_llm_reply(prompt: str, model_name: str, rounds: int) -> str:
    system_prompt = (
        f"Bạn là WXS-GPT chạy chế độ {model_name} với cấu hình tăng cường {rounds}x. "
        "Hãy phân tích kỹ, trả lời rõ ràng, chính xác và có cấu trúc."
    )
    payload = {
        "model": OLLAMA_MODEL,
        "prompt": f"{system_prompt}\n\nNgười dùng: {prompt}\nTrả lời:",
        "stream": False,
    }
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(f"{OLLAMA_URL}/api/generate", json=payload)
            if resp.status_code == 200:
                data = resp.json()
                reply_text = (data.get("response") or "").strip()
                if reply_text:
                    return reply_text
    except Exception:
        pass

    return (
        f"**[WXS-GPT · {model_name} · Deep {rounds}x]**\n\n"
        f"Đã tiếp nhận yêu cầu: `{prompt}`.\n"
        "Hiện chưa kết nối được tới máy chủ LLM nền (`OLLAMA_URL`), "
        "nhưng hệ thống backend, tài khoản và các lệnh quản trị đang hoạt động bình thường."
    )


@app.post("/api/chat")
async def api_chat(req: ChatRequest) -> JSONResponse:
    clean_user = _normalize_username(req.username)
    if clean_user:
        ban_info = _get_active_ban(clean_user)
        if ban_info:
            return JSONResponse(
                status_code=403,
                content={
                    "ok": False,
                    "banned": True,
                    "detail": f"@{clean_user} đang bị ban đến {ban_info.get('until_display')} — Lý do: {ban_info.get('reason')}",
                },
            )

    cmd_reply = _handle_admin_command(req.message, clean_user)
    if cmd_reply is not None:
        return JSONResponse({"ok": True, "reply": cmd_reply, "is_command": True})

    rounds = PRO_MULTIPLIER if (req.model or "").lower() == "wormgpt-pro" else 1
    reply = await _generate_llm_reply(req.message, req.model or DEFAULT_MODEL, rounds)
    return JSONResponse({"ok": True, "reply": reply, "multiplier": rounds})


@app.post("/api/chat/stream")
async def api_chat_stream(req: ChatRequest, request: Request) -> StreamingResponse:
    clean_user = _normalize_username(req.username)

    async def event_stream():
        if clean_user:
            ban_info = _get_active_ban(clean_user)
            if ban_info:
                msg = f"⛔ Tài khoản **@{clean_user}** đang bị ban đến **{ban_info.get('until_display')}**.\n- **Lý do:** {ban_info.get('reason')}"
                yield f"data: {json.dumps({'token': msg, 'done': True}, ensure_ascii=False)}\n\n"
                return

        cmd_reply = _handle_admin_command(req.message, clean_user)
        if cmd_reply is not None:
            yield f"data: {json.dumps({'token': cmd_reply, 'done': True}, ensure_ascii=False)}\n\n"
            return

        rounds = PRO_MULTIPLIER if (req.model or "").lower() == "wormgpt-pro" else 1
        full_text = await _generate_llm_reply(req.message, req.model or DEFAULT_MODEL, rounds)

        chunk_size = 24
        for idx in range(0, len(full_text), chunk_size):
            if await request.is_disconnected():
                break
            piece = full_text[idx : idx + chunk_size]
            yield f"data: {json.dumps({'token': piece, 'done': False}, ensure_ascii=False)}\n\n"
            await asyncio.sleep(0.015)

        yield f"data: {json.dumps({'token': '', 'done': True, 'multiplier': rounds}, ensure_ascii=False)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("PORT", "8000"))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=False)