from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from bs4 import BeautifulSoup
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

# ==================== ĐƯỜNG DẪN & KHỞI TẠO THƯ MỤC ====================
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
AUDIO_DIR = BASE_DIR / "audio"
STATIC_DIR = BASE_DIR / "static"
TEMPLATES_DIR = BASE_DIR / "templates"

DATA_DIR.mkdir(parents=True, exist_ok=True)
AUDIO_DIR.mkdir(parents=True, exist_ok=True)
STATIC_DIR.mkdir(parents=True, exist_ok=True)
TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)

USERS_FILE = DATA_DIR / "users.json"
CONVS_FILE = DATA_DIR / "conversations.json"
TRACKS_FILE = DATA_DIR / "tracks.json"
BANS_FILE = DATA_DIR / "bans.json"

# ==================== CẤU HÌNH MODEL & MỨC TĂNG CƯỜNG 2X - 5X ====================
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
DEFAULT_MODEL = os.getenv("WXS_DEFAULT_MODEL", "wxs-fast")
PRO_MODEL = "wormgpt-pro"
FALLBACK_MODEL = os.getenv("WXS_FALLBACK_MODEL", "huihui_ai/qwen3-abliterated:8b")
PRO_BACKEND_MODEL = os.getenv("WXS_PRO_BACKEND_MODEL", FALLBACK_MODEL)

DEFAULT_NUM_CTX = int(os.getenv("WXS_NUM_CTX", "4096"))
DEFAULT_NUM_PREDICT = int(os.getenv("WXS_NUM_PREDICT", "1024"))

raw_mult = int(os.getenv("WXS_PRO_MULTIPLIER", "10"))
PRO_MULTIPLIER = max(2, min(10, raw_mult))

ADMIN_SECRET_CODE = os.getenv("WXS_ADMIN_CODE", "1211842015")
INITIAL_CREDITS = 500
CHAT_CREDIT_COST = 1
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".flac", ".aac"}

# ==================== SYSTEM PROMPT: TƯ DUY SÂU & VIẾT CODE ĐẦY ĐỦ ====================
SYSTEM_PROMPT = """Bạn là WXS-GPT — trợ lý nghiên cứu bảo mật, kiến trúc hệ thống và lập trình chuyên sâu.
Quy tắc bắt buộc khi trả lời và viết code:
1. Đọc kỹ từng yêu cầu, ngữ cảnh, ràng buộc và mục tiêu trong câu hỏi của người dùng; trả lời đúng trọng tâm, bám sát từng ý chứ không nói lan man lệch đề.
2. Khi viết code, kiến trúc hoặc giải pháp kỹ thuật: KHÔNG viết rút gọn, KHÔNG cắt bớt phần cốt lõi, KHÔNG bỏ dở bằng `// TODO` hay `... phần còn lại tương tự`. Hãy viết code hoàn chỉnh, rõ ràng, có xử lý lỗi, kiểm tra đầu vào, cấu trúc modular và đầy đủ mọi chức năng người dùng yêu cầu.
3. Trình bày chi tiết, có chiều sâu kỹ thuật, giải thích rõ lý do lựa chọn thiết kế, các trường hợp biên (edge cases) và cách vận hành/kiểm thử.
4. Trả lời bằng tiếng Việt tự nhiên, rõ ràng; giữ nguyên tên biến, tên hàm, đường dẫn, câu lệnh và thuật ngữ kỹ thuật.
"""

PRO_REASONING_PROMPT = f"""Bạn đang vận hành ở chế độ WXS-PRO (mức tăng cường x{PRO_MULTIPLIER} về chiều sâu tư duy, phân tích và độ dài giải pháp).
Trước khi xuất câu trả lời cuối cùng, bạn BẮT BUỘC thực hiện chuỗi suy luận tư duy nội bộ ít nhất {PRO_MULTIPLIER} vòng liên tiếp:
- Vòng 1 (Bóc tách & hiểu sâu yêu cầu): Phân tích toàn bộ ý định người dùng, các yêu cầu trực tiếp và gián tiếp, điều kiện môi trường, định dạng đầu ra mong muốn và các điểm dễ hiểu sai.
- Vòng 2 (Phản biện & truy tìm lỗ hổng): Tự phản biện phương án đầu tiên — chỗ nào còn thiếu chức năng, chỗ nào dễ phát sinh bug/race condition/lỗi kiểu dữ liệu/lỗ hổng bảo mật, chỗ nào đang viết ngắn hoặc chưa đủ sâu?
- Vòng 3 (Thiết kế & mở rộng tối ưu): Xây dựng phương án hoàn chỉnh hơn, chặt chẽ hơn, xử lý đầy đủ trường hợp biên, dễ bảo trì và mở rộng.
- Vòng 4+ (Rà soát toàn diện & nâng cấp độ chi tiết): Đối chiếu lại toàn bộ câu hỏi của người dùng từng dòng một để đảm bảo không sót bất kỳ tính năng nào, code viết trọn vẹn không cắt ngắn, giải thích cặn kẽ và chính xác.

Sau khi hoàn tất đầy đủ các vòng suy luận trên, hãy xuất câu trả lời cuối cùng thật chi tiết, đầy đủ chức năng, code hoàn chỉnh và mạch lạc.
"""

MINECRAFT_FONT_CSS = """
@import url('https://fonts.googleapis.com/css2?family=Silkscreen:wght@400;700&family=VT323&display=swap');
:root {
  --wxs-mc-font: 'Silkscreen', 'VT323', 'Courier New', monospace;
}
body, input, textarea, select, button, div, span, p, h1, h2, h3, h4, a, label {
  font-family: var(--wxs-mc-font) !important;
  letter-spacing: 0.02em;
}
""".strip()

app = FastAPI(title="WXS-GPT Server")

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
app.mount("/audio", StaticFiles(directory=str(AUDIO_DIR)), name="audio")


# ==================== TIỆN ÍCH ĐỌC/GHI JSON AN TOÀN ====================
def _read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        raw = path.read_text(encoding="utf-8").strip()
        if not raw:
            return default
        return json.loads(raw)
    except Exception:
        return default


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_local() -> datetime:
    return datetime.now().astimezone()


def _now_iso() -> str:
    return _now_utc().isoformat()


def _format_dt_vn(dt: datetime) -> str:
    local_dt = dt.astimezone()
    return local_dt.strftime("%d/%m/%Y %H:%M:%S")


# ==================== QUẢN LÝ NGƯỜI DÙNG & DANH SÁCH BAN ====================
def _load_users() -> Dict[str, Dict[str, Any]]:
    data = _read_json(USERS_FILE, {})
    return data if isinstance(data, dict) else {}


def _save_users(users: Dict[str, Dict[str, Any]]) -> None:
    _write_json(USERS_FILE, users)


def _load_bans() -> Dict[str, Dict[str, Any]]:
    data = _read_json(BANS_FILE, {})
    return data if isinstance(data, dict) else {}


def _save_bans(bans: Dict[str, Dict[str, Any]]) -> None:
    _write_json(BANS_FILE, bans)


def _check_active_ban(username: str) -> Optional[Dict[str, Any]]:
    key = (username or "").strip().lower()
    if not key:
        return None
    bans = _load_bans()
    entry = bans.get(key)
    if not entry:
        return None
    expires_at = entry.get("expires_at")
    if expires_at:
        try:
            exp_dt = datetime.fromisoformat(expires_at)
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if _now_utc() >= exp_dt:
                bans.pop(key, None)
                _save_bans(bans)
                return None
        except Exception:
            pass
    return entry


def _extract_ban_duration_and_reason(tokens: List[str]) -> tuple[Optional[str], str, str, str]:
    """
    Trả về: (expires_at_iso, short_duration_label, time_display_full, reason)
    Thứ tự cột bảng ban: Tên người dùng | Thời gian (ngày/tháng/năm giờ:phút:giây) | Lý do
    Hỗ trợ: 1 min, 2min, 1 day, 2 day, 1 month, 2 month, perm / vĩnh viễn, hoặc không nhập thời gian.
    """
    now_dt = _now_utc()
    start_str = _format_dt_vn(now_dt)

    if not tokens:
        return None, "vĩnh viễn", f"Vĩnh viễn (từ {start_str})", "Vi phạm quy định hệ thống"

    unit_to_days_or_sec: Dict[str, tuple[str, int]] = {
        "s": ("seconds", 1), "sec": ("seconds", 1), "secs": ("seconds", 1),
        "second": ("seconds", 1), "seconds": ("seconds", 1), "giay": ("seconds", 1), "giây": ("seconds", 1),
        "m": ("minutes", 1), "min": ("minutes", 1), "mins": ("minutes", 1),
        "minute": ("minutes", 1), "minutes": ("minutes", 1), "phut": ("minutes", 1), "phút": ("minutes", 1),
        "h": ("hours", 1), "hr": ("hours", 1), "hrs": ("hours", 1),
        "hour": ("hours", 1), "hours": ("hours", 1), "gio": ("hours", 1), "giờ": ("hours", 1),
        "d": ("days", 1), "day": ("days", 1), "days": ("days", 1),
        "ngay": ("days", 1), "ngày": ("days", 1),
        "w": ("weeks", 1), "wk": ("weeks", 1), "wks": ("weeks", 1),
        "week": ("weeks", 1), "weeks": ("weeks", 1), "tuan": ("weeks", 1), "tuần": ("weeks", 1),
        "mo": ("days", 30), "mon": ("days", 30), "month": ("days", 30), "months": ("days", 30),
        "thang": ("days", 30), "tháng": ("days", 30),
    }

    first = tokens[0].strip().lower()
    if first in {"perm", "permanent", "forever", "vinhvien", "vĩnh", "vĩnh viễn"}:
        reason = " ".join(tokens[1:]).strip() or "Vi phạm quy định hệ thống"
        return None, "vĩnh viễn", f"Vĩnh viễn (từ {start_str})", reason

    m_joint = re.match(
        r"^(\d+)(s|sec|secs|second|seconds|giay|giây|m|min|mins|minute|minutes|phut|phút|h|hr|hrs|hour|hours|gio|giờ|d|day|days|ngay|ngày|w|wk|wks|week|weeks|tuan|tuần|mo|mon|month|months|thang|tháng)$",
        first,
    )
    if m_joint:
        val = int(m_joint.group(1))
        unit_raw = m_joint.group(2)
        kind, mult = unit_to_days_or_sec[unit_raw]
        delta = timedelta(**{kind: val * mult})
        exp_dt = now_dt + delta
        reason = " ".join(tokens[1:]).strip() or "Vi phạm quy định hệ thống"
        time_full = f"{val} {unit_raw} | {start_str} -> {_format_dt_vn(exp_dt)}"
        return exp_dt.isoformat(), f"{val} {unit_raw}", time_full, reason

    if first.isdigit() and len(tokens) >= 2:
        second = tokens[1].strip().lower()
        if second in unit_to_days_or_sec:
            val = int(first)
            kind, mult = unit_to_days_or_sec[second]
            delta = timedelta(**{kind: val * mult})
            exp_dt = now_dt + delta
            reason = " ".join(tokens[2:]).strip() or "Vi phạm quy định hệ thống"
            time_full = f"{val} {second} | {start_str} -> {_format_dt_vn(exp_dt)}"
            return exp_dt.isoformat(), f"{val} {second}", time_full, reason

    reason = " ".join(tokens).strip() or "Vi phạm quy định hệ thống"
    return None, "vĩnh viễn", f"Vĩnh viễn (từ {start_str})", reason


def _build_ban_board_text(bans: Dict[str, Dict[str, Any]], heading: str = "BẢNG BAN TÀI KHOẢN") -> str:
    rows: List[tuple[str, str, str]] = []
    for key in list(bans.keys()):
        active = _check_active_ban(key)
        if not active:
            continue
        u_disp = f"@{active.get('username', key)}"
        t_disp = str(active.get("time_display") or active.get("duration_label") or "vĩnh viễn")
        r_disp = str(active.get("reason") or "Vi phạm quy định hệ thống")
        rows.append((u_disp, t_disp, r_disp))

    if not rows:
        return f"{heading}\n+----------------+-----------------------------------------------+----------------------------+\n| Tên người dùng | Thời gian (ngày/tháng/năm giờ:phút:giây)    | Lý do                      |\n+----------------+-----------------------------------------------+----------------------------+\n| (Trống)        | -                                             | -                          |\n+----------------+-----------------------------------------------+----------------------------+"

    c1 = max(len("Tên người dùng"), *(len(r[0]) for r in rows))
    c2 = max(len("Thời gian (ngày/tháng/năm giờ:phút:giây)"), *(len(r[1]) for r in rows))
    c3 = max(len("Lý do"), *(len(r[2]) for r in rows))

    sep = f"+-{'-' * c1}-+-{'-' * c2}-+-{'-' * c3}-+"
    header = f"| {'Tên người dùng'.ljust(c1)} | {'Thời gian (ngày/tháng/năm giờ:phút:giây)'.ljust(c2)} | {'Lý do'.ljust(c3)} |"
    lines = [heading, sep, header, sep]
    for u_val, t_val, r_val in rows:
        lines.append(f"| {u_val.ljust(c1)} | {t_val.ljust(c2)} | {r_val.ljust(c3)} |")
    lines.append(sep)
    return "\n".join(lines)


def _public_user(u: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "username": u.get("username", ""),
        "role": u.get("role", "user"),
        "credits": int(u.get("credits", 0)),
    }


def _get_or_create_user(
    username: str,
    password: Optional[str] = None,
    code_secret: Optional[str] = None,
    create_if_missing: bool = False,
) -> Dict[str, Any]:
    clean = (username or "").strip()
    if not clean:
        raise HTTPException(status_code=400, detail="Tên người dùng không được để trống.")
    key = clean.lower()

    ban = _check_active_ban(clean)
    if ban:
        raise HTTPException(
            status_code=403,
            detail={
                "message": f"Tài khoản '{clean}' đã bị khóa ({ban.get('time_display') or ban.get('duration_label', 'vĩnh viễn')}). Lý do: {ban.get('reason', 'Vi phạm quy định')}",
                "ban": ban,
            },
        )

    users = _load_users()
    clean_secret = (code_secret or "").strip()
    expected_secret = (os.getenv("WXS_ADMIN_CODE") or ADMIN_SECRET_CODE or "1211842015").strip()
    is_admin_secret = bool(clean_secret and clean_secret == expected_secret)

    if key in users:
        user = users[key]
        if password and user.get("password") and user["password"] != password:
            raise HTTPException(status_code=401, detail="Mật khẩu không chính xác.")
        if password and not user.get("password"):
            user["password"] = password
        if is_admin_secret:
            user["role"] = "admin"
            if int(user.get("credits", 0)) < INITIAL_CREDITS:
                user["credits"] = INITIAL_CREDITS
        users[key] = user
        _save_users(users)
        return user

    if not create_if_missing:
        raise HTTPException(status_code=404, detail="Tài khoản chưa tồn tại. Vui lòng bấm Đăng kí.")

    role = "admin" if is_admin_secret else "user"
    user = {
        "username": clean,
        "password": password or "",
        "role": role,
        "credits": INITIAL_CREDITS,
        "created_at": _now_iso(),
    }
    users[key] = user
    _save_users(users)
    return user


# ==================== QUẢN LÝ LỊCH SỬ TRÒ CHUYỆN ====================
def _load_convs() -> Dict[str, Dict[str, Any]]:
    data = _read_json(CONVS_FILE, {})
    return data if isinstance(data, dict) else {}


def _save_convs(convs: Dict[str, Dict[str, Any]]) -> None:
    _write_json(CONVS_FILE, convs)


# ==================== QUẢN LÝ NHẠC (TRACKS) ====================
def _load_tracks() -> List[Dict[str, Any]]:
    data = _read_json(TRACKS_FILE, [])
    return data if isinstance(data, list) else []


def _save_tracks(tracks: List[Dict[str, Any]]) -> None:
    _write_json(TRACKS_FILE, tracks)


def _sync_audio_folder(tracks: List[Dict[str, Any]]) -> tuple[List[Dict[str, Any]], int]:
    existing_files = {str(t.get("filename", "")).lower() for t in tracks}
    valid_tracks: List[Dict[str, Any]] = []
    for t in tracks:
        fname = str(t.get("filename", ""))
        if fname and (AUDIO_DIR / fname).exists():
            valid_tracks.append(t)

    added = 0
    for p in sorted(AUDIO_DIR.iterdir()):
        if not p.is_file() or p.suffix.lower() not in AUDIO_EXTS:
            continue
        if p.name.lower() in existing_files:
            continue
        track_id = f"trk-{int(p.stat().st_mtime * 1000)}-{abs(hash(p.name)) % 10000}"
        valid_tracks.append({
            "id": track_id,
            "title": p.stem,
            "filename": p.name,
            "url": f"/audio/{urllib.parse.quote(p.name)}",
        })
        existing_files.add(p.name.lower())
        added += 1

    return valid_tracks, added


# ==================== TRA CỨU WEB & YOUTUBE NHẸ ====================
def _fetch_url_excerpt(url: str, max_chars: int = 2200) -> str:
    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) WXS-GPT/1.0"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        title = (soup.title.string or "").strip() if soup.title and soup.title.string else url
        text = " ".join(soup.get_text(separator=" ").split())
        return f"[{title}] ({url})\n{text[:max_chars]}"
    except Exception as exc:
        return f"[{url}] Không thể tải nội dung trực tiếp: {exc}"


def _build_web_context(prompt: str) -> str:
    urls = re.findall(r"https?://[^\s<>\"']+", prompt)
    if not urls:
        return ""
    snippets = [_fetch_url_excerpt(u) for u in urls[:2]]
    return "Thông tin trích xuất từ liên kết người dùng cung cấp:\n\n" + "\n\n---\n\n".join(snippets)


# ==================== XỬ LÝ LỆNH QUẢN TRỊ TRONG CHAT ====================
def _handle_slash_command(username: str, text: str) -> Optional[Dict[str, Any]]:
    raw = text.strip()
    if not raw.startswith("/"):
        return None

    parts = raw.split()
    cmd = parts[0].lower()

    if cmd in {"/banlist", "/banboard"}:
        bans = _load_bans()
        reply = _build_ban_board_text(bans, heading="BẢNG BAN HIỆN TẠI")
        return {"reply": reply}

    caller = _get_or_create_user(username, create_if_missing=False)
    is_admin = caller.get("role") == "admin"

    if cmd == "/ogive":
        if not is_admin:
            return {"reply": "Lỗi: Chỉ tài khoản ADMIN mới được dùng lệnh /ogive."}
        if len(parts) < 3:
            return {"reply": "Cú pháp: /ogive <username> <so_credits>"}
        target_name = parts[1].lstrip("@")
        try:
            amount = int(parts[2])
        except ValueError:
            return {"reply": "Số credits phải là số nguyên."}
        target = _get_or_create_user(target_name, create_if_missing=True)
        users = _load_users()
        users[target_name.lower()]["credits"] = int(target.get("credits", 0)) + amount
        _save_users(users)
        return {"reply": f"Đã cộng {amount} credits cho @{target_name}. Số dư mới: {users[target_name.lower()]['credits']}"}

    if cmd in {"/banned", "/ban"}:
        if not is_admin:
            return {"reply": "Lỗi: Chỉ tài khoản ADMIN mới được dùng lệnh /banned."}
        if len(parts) < 2:
            return {"reply": "Cú pháp: /banned @<username> [1 min | 2 day | 1 month | ...] [lý_do]"}
        target_name = parts[1].lstrip("@")
        exp_iso, dur_label, time_display, reason = _extract_ban_duration_and_reason(parts[2:])

        bans = _load_bans()
        bans[target_name.lower()] = {
            "username": target_name,
            "banned_by": username,
            "reason": reason,
            "duration_label": dur_label,
            "time_display": time_display,
            "expires_at": exp_iso,
            "created_at": _now_iso(),
        }
        _save_bans(bans)
        board_text = _build_ban_board_text(bans, heading=f"ĐÃ BAN @{target_name} — BẢNG BAN")
        return {"reply": board_text}

    if cmd == "/unban":
        if not is_admin:
            return {"reply": "Lỗi: Chỉ tài khoản ADMIN mới được dùng lệnh /unban."}
        if len(parts) < 2:
            return {"reply": "Cú pháp: /unban <username>"}
        target_name = parts[1].lstrip("@").lower()
        bans = _load_bans()
        if target_name in bans:
            bans.pop(target_name, None)
            _save_bans(bans)
            board_text = _build_ban_board_text(bans, heading=f"ĐÃ GỠ BAN @{target_name} — BẢNG BAN CÒN LẠI")
            return {"reply": board_text}
        return {"reply": f"@{target_name} hiện không có trong danh sách ban."}

    return {"reply": f"Không nhận diện được lệnh '{cmd}'. Các lệnh hỗ trợ: /ogive, /banned, /unban, /banlist."}


# ==================== PYDANTIC MODELS ====================
class AuthPayload(BaseModel):
    username: str
    password: Optional[str] = None
    code_secret: Optional[str] = None


class ChatMessageItem(BaseModel):
    role: str
    content: str


class ChatPayload(BaseModel):
    username: str
    model: Optional[str] = None
    messages: List[ChatMessageItem]


class ConversationPayload(BaseModel):
    id: str
    username: str
    title: str
    messages: List[ChatMessageItem]


# ==================== ROUTES GIAO DIỆN & FAVICON ====================
def _render_html_with_minecraft_font() -> str:
    html_path = TEMPLATES_DIR / "index.html"
    if not html_path.exists():
        return f"<html><head><style>{MINECRAFT_FONT_CSS}</style></head><body><h1>WXS-GPT</h1><p>Thiếu templates/index.html</p></body></html>"
    content = html_path.read_text(encoding="utf-8")
    font_tag = f"<style id=\"wxs-minecraft-font-override\">\n{MINECRAFT_FONT_CSS}\n</style>"
    if "id=\"wxs-minecraft-font-override\"" not in content:
        if "</head>" in content:
            content = content.replace("</head>", f"{font_tag}\n</head>", 1)
        else:
            content = font_tag + "\n" + content
    return content


@app.get("/", response_class=HTMLResponse)
async def serve_landing() -> HTMLResponse:
    return HTMLResponse(_render_html_with_minecraft_font())


@app.get("/app", response_class=HTMLResponse)
async def serve_app() -> HTMLResponse:
    return HTMLResponse(_render_html_with_minecraft_font())


@app.get("/favicon.ico")
async def serve_favicon() -> Any:
    ico_path = STATIC_DIR / "favicon.ico"
    if ico_path.exists():
        return FileResponse(str(ico_path))
    avatar_path = STATIC_DIR / "avatar.jpeg"
    if avatar_path.exists():
        return FileResponse(str(avatar_path), media_type="image/jpeg")
    return JSONResponse({"ok": True}, status_code=200)


# ==================== API XÁC THỰC & USER ====================
@app.post("/api/register")
async def api_register(payload: AuthPayload) -> JSONResponse:
    users = _load_users()
    key = payload.username.strip().lower()
    if not key:
        raise HTTPException(status_code=400, detail="Tên người dùng không được để trống.")
    if key in users:
        raise HTTPException(status_code=409, detail="Tên người dùng đã tồn tại. Vui lòng chọn tên khác hoặc Đăng nhập.")
    user = _get_or_create_user(
        payload.username,
        password=payload.password,
        code_secret=payload.code_secret,
        create_if_missing=True,
    )
    return JSONResponse({"user": _public_user(user)})


@app.post("/api/login")
async def api_login(payload: AuthPayload) -> JSONResponse:
    user = _get_or_create_user(
        payload.username,
        password=payload.password,
        code_secret=payload.code_secret,
        create_if_missing=False,
    )
    return JSONResponse({"user": _public_user(user)})


@app.get("/api/user/{username}")
async def api_get_user(username: str) -> JSONResponse:
    user = _get_or_create_user(username, create_if_missing=False)
    return JSONResponse(_public_user(user))


# ==================== API LỊCH SỬ TRÒ CHUYỆN ====================
@app.get("/api/conversations")
async def api_list_conversations(username: str = Query(...)) -> JSONResponse:
    convs = _load_convs()
    uname_lower = username.strip().lower()
    items = [
        c for c in convs.values()
        if str(c.get("username", "")).strip().lower() == uname_lower
    ]
    items.sort(key=lambda x: str(x.get("updated_at", "")), reverse=True)
    return JSONResponse(items)


@app.post("/api/conversations")
async def api_save_conversation(payload: ConversationPayload) -> JSONResponse:
    convs = _load_convs()
    convs[payload.id] = {
        "id": payload.id,
        "username": payload.username.strip(),
        "title": payload.title.strip() or "Cuộc trò chuyện mới",
        "messages": [m.model_dump() for m in payload.messages],
        "updated_at": _now_iso(),
    }
    _save_convs(convs)
    return JSONResponse({"ok": True, "id": payload.id})


@app.delete("/api/conversations/{conv_id}")
async def api_delete_conversation(conv_id: str) -> JSONResponse:
    convs = _load_convs()
    if conv_id not in convs:
        raise HTTPException(status_code=404, detail="Không tìm thấy cuộc trò chuyện.")
    convs.pop(conv_id, None)
    _save_convs(convs)
    return JSONResponse({"ok": True, "deleted_id": conv_id})


# ==================== API TRÌNH PHÁT NHẠC ====================
@app.get("/api/tracks")
async def api_get_tracks() -> JSONResponse:
    tracks, added = _sync_audio_folder(_load_tracks())
    if added > 0 or len(tracks) != len(_load_tracks()):
        _save_tracks(tracks)
    return JSONResponse(tracks)


@app.post("/api/tracks/upload")
async def api_upload_track(file: UploadFile = File(...)) -> JSONResponse:
    orig_name = Path(file.filename or "track.mp3").name
    ext = Path(orig_name).suffix.lower()
    if ext not in AUDIO_EXTS:
        raise HTTPException(status_code=400, detail=f"Định dạng không hỗ trợ: {ext}")

    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", orig_name)
    if not safe_name or safe_name.startswith("."):
        safe_name = f"audio_{int(_now_utc().timestamp())}{ext}"
    dest = AUDIO_DIR / safe_name
    if dest.exists():
        dest = AUDIO_DIR / f"{dest.stem}_{int(_now_utc().timestamp())}{ext}"

    data = await file.read()
    dest.write_bytes(data)

    tracks = _load_tracks()
    created = {
        "id": f"trk-{int(_now_utc().timestamp() * 1000)}",
        "title": dest.stem,
        "filename": dest.name,
        "url": f"/audio/{urllib.parse.quote(dest.name)}",
    }
    tracks.append(created)
    _save_tracks(tracks)
    return JSONResponse(created)


@app.post("/api/tracks/scan")
async def api_scan_tracks() -> JSONResponse:
    tracks, added = _sync_audio_folder(_load_tracks())
    _save_tracks(tracks)
    return JSONResponse({"tracks": tracks, "added": added})


@app.delete("/api/tracks/{track_id}")
async def api_delete_track(track_id: str) -> JSONResponse:
    tracks = _load_tracks()
    kept: List[Dict[str, Any]] = []
    removed: Optional[Dict[str, Any]] = None
    for t in tracks:
        if str(t.get("id")) == track_id:
            removed = t
        else:
            kept.append(t)
    if not removed:
        raise HTTPException(status_code=404, detail="Không tìm thấy bài nhạc.")
    fname = removed.get("filename")
    if fname:
        fpath = AUDIO_DIR / str(fname)
        if fpath.exists():
            try:
                fpath.unlink()
            except Exception:
                pass
    _save_tracks(kept)
    return JSONResponse({"ok": True, "deleted_id": track_id})


# ==================== API MODELS & CHAT STREAMING ====================
@app.get("/api/models")
async def api_models() -> JSONResponse:
    models: List[str] = []
    online = False
    try:
        req = urllib.request.Request(f"{OLLAMA_URL}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=3) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
            online = True
            for item in payload.get("models", []):
                name = item.get("name") or item.get("model")
                if name and name not in models:
                    models.append(str(name))
    except Exception:
        online = False

    for m in (DEFAULT_MODEL, PRO_MODEL, FALLBACK_MODEL):
        if m not in models:
            models.append(m)

    return JSONResponse({
        "online": online,
        "default": DEFAULT_MODEL,
        "pro_model": PRO_MODEL,
        "pro_multiplier": PRO_MULTIPLIER,
        "models": models,
    })


def _sanitize_history_messages(msgs: List[ChatMessageItem]) -> List[Dict[str, str]]:
    cleaned: List[Dict[str, str]] = []
    for m in msgs:
        role = m.role if m.role in {"user", "assistant", "system"} else "user"
        content = (m.content or "").strip()
        if content:
            cleaned.append({"role": role, "content": content})
    return cleaned


@app.post("/api/chat")
async def api_chat(payload: ChatPayload) -> Any:
    user = _get_or_create_user(payload.username, create_if_missing=False)
    if not payload.messages:
        raise HTTPException(status_code=400, detail="Tin nhắn trống.")

    last_user_msg = ""
    for m in reversed(payload.messages):
        if m.role == "user" and (m.content or "").strip():
            last_user_msg = m.content.strip()
            break

    cmd_result = _handle_slash_command(user["username"], last_user_msg)
    if cmd_result is not None:
        fresh_user = _get_or_create_user(user["username"], create_if_missing=False)
        return JSONResponse({
            "reply": cmd_result["reply"],
            "credits": int(fresh_user.get("credits", 0)),
        })

    users = _load_users()
    key = user["username"].strip().lower()
    current_credits = int(users[key].get("credits", 0))
    if user.get("role") != "admin":
        if current_credits < CHAT_CREDIT_COST:
            raise HTTPException(status_code=402, detail="Không đủ credits. Vui lòng liên hệ ADMIN hoặc nạp thêm.")
        users[key]["credits"] = current_credits - CHAT_CREDIT_COST
        _save_users(users)
        current_credits = users[key]["credits"]

    chosen_model = (payload.model or DEFAULT_MODEL).strip()
    is_pro = chosen_model.lower() == PRO_MODEL
    target_ollama_model = (
        PRO_BACKEND_MODEL
        if is_pro
        else (FALLBACK_MODEL if chosen_model == DEFAULT_MODEL else chosen_model)
    )

    web_ctx = _build_web_context(last_user_msg)
    formatted_messages: List[Dict[str, str]] = [
        {"role": "system", "content": SYSTEM_PROMPT}
    ]
    if is_pro:
        formatted_messages.append({"role": "system", "content": PRO_REASONING_PROMPT})
    if web_ctx:
        formatted_messages.append({"role": "system", "content": web_ctx})

    history_window = payload.messages[-(40 if is_pro else 16):]
    formatted_messages.extend(_sanitize_history_messages(history_window))

    mult = PRO_MULTIPLIER if is_pro else 1
    ollama_body = {
        "model": target_ollama_model,
        "messages": formatted_messages,
        "stream": True,
        "think": True if is_pro else False,
        "keep_alive": "60m",
        "options": {
            "num_ctx": DEFAULT_NUM_CTX * mult,
            "num_predict": DEFAULT_NUM_PREDICT * mult,
            "temperature": 0.55 if is_pro else 0.45,
            "repeat_penalty": 1.22,
        },
    }

    def event_generator():
        try:
            req = urllib.request.Request(
                f"{OLLAMA_URL}/api/chat",
                data=json.dumps(ollama_body).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=180) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except Exception:
                        continue
                    msg_obj = chunk.get("message") or {}
                    piece = msg_obj.get("content") or ""
                    if piece:
                        yield piece
                    if chunk.get("done"):
                        break
        except Exception as exc:
            yield (
                f"[WXS-GPT | {chosen_model} | x{mult}]\n"
                f"Không thể kết nối tới model backend ({OLLAMA_URL}) cho model '{target_ollama_model}'.\n"
                f"Chi tiết lỗi: {exc}"
            )

    return StreamingResponse(event_generator(), media_type="text/plain; charset=utf-8")