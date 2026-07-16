#!/usr/bin/env python3
"""YuNi Bridge: a small, persistent LAN file-transfer server."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
import uuid
import webbrowser
import sys
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, Request, jsonify, request, send_file, send_from_directory
from werkzeug.exceptions import RequestEntityTooLarge


PORT = int(os.environ.get("YUNI_BRIDGE_PORT", "53317"))
if getattr(sys, "frozen", False):
    FRONTEND_DIR = Path(sys._MEIPASS)
    DATA_DIR = Path(sys.executable).resolve().parent
else:
    FRONTEND_DIR = Path(__file__).resolve().parent.parent
    DATA_DIR = FRONTEND_DIR
RECEIVE_DIR = DATA_DIR / "received"
DEVICE_INBOX_DIR = RECEIVE_DIR / ".device-inboxes"
RUNTIME_DIR = DATA_DIR / "runtime"
TUNNEL_STATE_FILE = RUNTIME_DIR / "tunnel.json"
REMOTE_AUTH_FILE = RECEIVE_DIR / ".remote-devices.json"
RECEIVE_DIR.mkdir(exist_ok=True)
DEVICE_INBOX_DIR.mkdir(exist_ok=True)
RUNTIME_DIR.mkdir(exist_ok=True)

HOST_NAME = socket.gethostname()
DEVICE_TTL_SECONDS = 18
REMOTE_IDLE_TTL_SECONDS = 10 * 60
REMOTE_AUTH_SAVE_INTERVAL_SECONDS = 10
MAX_UPLOAD_BYTES = 8 * 1024 * 1024 * 1024
FILE_COPY_BUFFER_BYTES = 1024 * 1024
PAIRING_TTL_SECONDS = 10 * 60
PAIRING_ATTEMPT_WINDOW = 60
PAIRING_ATTEMPT_LIMIT = 8
ID_PATTERN = re.compile(r"^[a-f0-9]{32}$")
WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

class BridgeRequest(Request):
    def _get_file_stream(self, total_content_length, content_type, filename=None, content_length=None):
        upload_dir = RUNTIME_DIR / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        stream = tempfile.NamedTemporaryFile(
            mode="w+b",
            prefix="yuni-upload-",
            suffix=".tmp",
            dir=upload_dir,
            delete=False,
        )
        streams = getattr(self, "_yuni_upload_streams", [])
        streams.append(stream)
        self._yuni_upload_streams = streams
        return stream


app = Flask(__name__, static_folder=None)
app.request_class = BridgeRequest
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES

devices: dict[str, dict] = {}
devices_lock = threading.RLock()
storage_lock = threading.RLock()
remote_auth_lock = threading.RLock()
pairing_lock = threading.RLock()
pairing_attempts: dict[str, list[float]] = {}
remote_authorizations: dict[str, dict] = {}
remote_auth_saved_at = 0.0
pairing_code = ""
pairing_expires_at = 0.0


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def local_ipv4_addresses() -> list[str]:
    addresses: set[str] = set()
    for destination in (("192.0.2.1", 80), ("8.8.8.8", 80)):
        try:
            probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            probe.settimeout(0.2)
            probe.connect(destination)
            addresses.add(probe.getsockname()[0])
            probe.close()
        except OSError:
            pass
    return sorted(ip for ip in addresses if not ip.startswith("127."))


def valid_ip(value: object) -> str:
    candidate = str(value or "").split(",", 1)[0].strip()
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return ""


def request_client_ip() -> str:
    forwarded = valid_ip(request.headers.get("CF-Connecting-IP"))
    return forwarded or valid_ip(request.remote_addr) or "unknown"


def request_scope() -> str:
    if request.headers.get("CF-Connecting-IP") or request.headers.get("Cf-Ray"):
        return "remote"
    try:
        address = ipaddress.ip_address(request.remote_addr or "")
    except ValueError:
        return "remote"
    if address.is_loopback:
        return "host"
    if address.is_private or address.is_link_local:
        return "lan"
    return "remote"


def request_is_local() -> bool:
    return request_scope() == "host"


def credential_digest(secret: str) -> str:
    import hashlib
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def load_remote_authorizations() -> None:
    global remote_authorizations, remote_auth_saved_at
    try:
        payload = json.loads(REMOTE_AUTH_FILE.read_text(encoding="utf-8"))
        devices_payload = payload.get("devices", {})
        remote_authorizations = devices_payload if isinstance(devices_payload, dict) else {}
    except (OSError, ValueError, TypeError):
        remote_authorizations = {}
    remote_auth_saved_at = time.time()


def save_remote_authorizations() -> None:
    global remote_auth_saved_at
    temporary = REMOTE_AUTH_FILE.with_suffix(".tmp")
    payload = {"version": 1, "devices": remote_authorizations}
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(REMOTE_AUTH_FILE)
    remote_auth_saved_at = time.time()


def rotate_pairing_code() -> tuple[str, float]:
    global pairing_code, pairing_expires_at
    with pairing_lock:
        pairing_code = f"{secrets.randbelow(1_000_000):06d}"
        pairing_expires_at = time.time() + PAIRING_TTL_SECONDS
        return pairing_code, pairing_expires_at


def current_pairing_code() -> tuple[str, float]:
    with pairing_lock:
        if not pairing_code or pairing_expires_at <= time.time():
            return rotate_pairing_code()
        return pairing_code, pairing_expires_at


def pairing_attempt_allowed(client_ip: str) -> bool:
    now = time.time()
    cutoff = now - PAIRING_ATTEMPT_WINDOW
    with pairing_lock:
        attempts = [stamp for stamp in pairing_attempts.get(client_ip, []) if stamp >= cutoff]
        if len(attempts) >= PAIRING_ATTEMPT_LIMIT:
            pairing_attempts[client_ip] = attempts
            return False
        attempts.append(now)
        pairing_attempts[client_ip] = attempts
        return True


def remote_credential_is_authorized(device_id: str, secret: str) -> bool:
    if not valid_credential(device_id) or not valid_credential(secret):
        return False
    now = time.time()
    expired = False
    with remote_auth_lock:
        saved = remote_authorizations.get(device_id)
        if not saved or not secrets.compare_digest(saved.get("secret_hash", ""), credential_digest(secret)):
            return False
        try:
            last_seen = float(saved.get("last_seen", 0))
        except (TypeError, ValueError):
            last_seen = 0
        if now - last_seen > REMOTE_IDLE_TTL_SECONDS:
            remote_authorizations.pop(device_id, None)
            save_remote_authorizations()
            expired = True
        else:
            saved["last_seen"] = now
            if now - remote_auth_saved_at >= REMOTE_AUTH_SAVE_INTERVAL_SECONDS:
                save_remote_authorizations()
    if expired:
        with devices_lock:
            devices.pop(device_id, None)
        return False
    return True


def authorize_remote_device(device_id: str, secret: str, name: str, kind: str) -> None:
    now = time.time()
    with remote_auth_lock:
        remote_authorizations[device_id] = {
            "secret_hash": credential_digest(secret),
            "name": name,
            "kind": kind,
            "paired_at": utc_now(),
            "last_seen": now,
        }
        save_remote_authorizations()


def cleanup_remote_authorizations(now: float | None = None) -> None:
    current_time = time.time() if now is None else now
    with remote_auth_lock:
        expired_ids = []
        for device_id, saved in remote_authorizations.items():
            try:
                last_seen = float(saved.get("last_seen", 0))
            except (TypeError, ValueError):
                last_seen = 0
            if current_time - last_seen > REMOTE_IDLE_TTL_SECONDS:
                expired_ids.append(device_id)
        for device_id in expired_ids:
            remote_authorizations.pop(device_id, None)
        if expired_ids:
            save_remote_authorizations()
    if expired_ids:
        with devices_lock:
            for device_id in expired_ids:
                devices.pop(device_id, None)


def tunnel_status() -> dict | None:
    try:
        payload = json.loads(TUNNEL_STATE_FILE.read_text(encoding="utf-8"))
        if time.time() - float(payload.get("updated_at", 0)) > 15:
            return None
        url = str(payload.get("url", ""))
        return payload if re.fullmatch(r"https://[a-z0-9-]+\.trycloudflare\.com", url) else None
    except (OSError, ValueError, TypeError):
        return None


load_remote_authorizations()
rotate_pairing_code()


def clean_display_name(value: object, fallback: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", str(value or "")).strip()
    return name[:48] or fallback


def valid_credential(value: object) -> bool:
    return bool(ID_PATTERN.fullmatch(str(value or "")))


def cleanup_devices() -> None:
    cleanup_remote_authorizations()
    cutoff = time.time() - DEVICE_TTL_SECONDS
    with devices_lock:
        expired = [device_id for device_id, item in devices.items() if item["last_seen"] < cutoff]
        for device_id in expired:
            devices.pop(device_id, None)


def authenticate_device() -> tuple[dict | None, tuple | None]:
    device_id = request.headers.get("X-Device-ID") or request.args.get("device_id")
    secret = request.headers.get("X-Device-Secret") or request.args.get("secret")
    with devices_lock:
        device = devices.get(device_id or "")
        if not device or device["secret"] != secret:
            return None, (jsonify({"error": "设备会话已失效，请刷新页面"}), 401)
        authenticated = dict(device)
    if authenticated.get("origin") == "remote" and not remote_credential_is_authorized(authenticated["id"], authenticated["secret"]):
        return None, (jsonify({"error": "远程配对已过期，请重新输入配对码"}), 401)
    with devices_lock:
        current = devices.get(authenticated["id"])
        if not current or current["secret"] != authenticated["secret"]:
            return None, (jsonify({"error": "设备会话已失效，请刷新页面"}), 401)
        current["last_seen"] = time.time()
        return dict(current), None


def sanitize_part(value: str, fallback: str = "未命名文件") -> str:
    value = re.sub(r"[<>:\"/\\|?*\x00-\x1f]", "_", value).strip(" .")
    if not value:
        value = fallback
    if value.upper().split(".")[0] in WINDOWS_RESERVED:
        value = "_" + value
    return value[:160]


def safe_relative_path(value: object, fallback: str) -> Path:
    raw = str(value or fallback).replace("\\", "/")
    parts = [part for part in raw.split("/") if part not in {"", ".", ".."}]
    cleaned = [sanitize_part(part, "文件") for part in parts[-12:]]
    return Path(*cleaned) if cleaned else Path(sanitize_part(fallback))


def unique_path(root: Path, relative: Path) -> Path:
    candidate = root / relative
    candidate.parent.mkdir(parents=True, exist_ok=True)
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    for index in range(2, 10000):
        alternate = candidate.with_name(f"{stem} ({index}){suffix}")
        if not alternate.exists():
            return alternate
    return candidate.with_name(f"{stem}-{uuid.uuid4().hex[:8]}{suffix}")


def cleanup_upload_temps(max_age_seconds: int = 3600) -> None:
    upload_dir = RUNTIME_DIR / "uploads"
    if not upload_dir.is_dir():
        return
    cutoff = time.time() - max_age_seconds
    for path in upload_dir.glob("yuni-upload-*.tmp"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass


def persist_uploaded_file(uploaded, destination: Path) -> None:
    stream_name = getattr(uploaded.stream, "name", "")
    temporary = Path(stream_name) if isinstance(stream_name, str) and stream_name else None
    if temporary and temporary.is_file():
        uploaded.close()
        os.replace(temporary, destination)
        return
    uploaded.save(destination, buffer_size=FILE_COPY_BUFFER_BYTES)


@app.teardown_request
def cleanup_request_uploads(_error) -> None:
    upload_dir = (RUNTIME_DIR / "uploads").resolve()
    for stream in getattr(request, "_yuni_upload_streams", []):
        stream_name = getattr(stream, "name", "")
        temporary = Path(stream_name) if isinstance(stream_name, str) and stream_name else None
        try:
            stream.close()
            if temporary and temporary.resolve().parent == upload_dir and temporary.is_file():
                temporary.unlink()
        except OSError:
            pass


def transfer_root(recipient_id: str, transfer_id: str) -> Path:
    day = datetime.now().strftime("%Y-%m-%d")
    if recipient_id == "host":
        return RECEIVE_DIR / day / transfer_id
    return DEVICE_INBOX_DIR / recipient_id / day / transfer_id


def write_metadata(root: Path, metadata: dict) -> None:
    temporary = root / ".transfer.tmp"
    destination = root / ".transfer.json"
    temporary.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(destination)


def load_metadata(meta_path: Path) -> dict | None:
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        data["_root"] = str(meta_path.parent)
        return data
    except (OSError, ValueError, TypeError):
        return None


def inbox_for(recipient_id: str) -> list[dict]:
    base = RECEIVE_DIR if recipient_id == "host" else DEVICE_INBOX_DIR / recipient_id
    if not base.exists():
        return []
    results = []
    for path in base.rglob(".transfer.json"):
        if recipient_id == "host" and DEVICE_INBOX_DIR in path.parents:
            continue
        item = load_metadata(path)
        if item and item.get("recipient_id") == recipient_id:
            item.pop("_root", None)
            results.append(item)
    return sorted(results, key=lambda item: item.get("created_at", ""), reverse=True)


def find_transfer(transfer_id: str) -> dict | None:
    if not valid_credential(transfer_id):
        return None
    for path in RECEIVE_DIR.rglob(".transfer.json"):
        item = load_metadata(path)
        if item and item.get("id") == transfer_id:
            return item
    return None


def recipient_for(device: dict) -> str:
    return "host" if device.get("role") == "host" else device["id"]


@app.get("/")
def index():
    return send_from_directory(FRONTEND_DIR, "index.html")


@app.get("/manifest.json")
def manifest():
    return send_from_directory(FRONTEND_DIR, "manifest.json")


@app.get("/sw.js")
def service_worker():
    response = send_from_directory(FRONTEND_DIR, "sw.js")
    response.headers["Cache-Control"] = "no-cache"
    response.headers["Service-Worker-Allowed"] = "/"
    return response


@app.get("/css/<path:filename>")
def serve_css(filename: str):
    return send_from_directory(FRONTEND_DIR / "css", filename)


@app.get("/js/<path:filename>")
def serve_js(filename: str):
    return send_from_directory(FRONTEND_DIR / "js", filename)


@app.get("/assets/<path:filename>")
def serve_assets(filename: str):
    return send_from_directory(FRONTEND_DIR / "assets", filename)


@app.get("/api/status")
def api_status():
    addresses = local_ipv4_addresses()
    tunnel = tunnel_status() if request_scope() == "host" else None
    return jsonify({
        "name": HOST_NAME,
        "port": PORT,
        "addresses": addresses,
        "urls": [f"http://{address}:{PORT}" for address in addresses],
        "version": "2.0.0",
        "max_upload_bytes": MAX_UPLOAD_BYTES,
        "remote_url": tunnel.get("url") if tunnel else None,
        "request_scope": request_scope(),
    })


@app.post("/api/device/register")
def register_device():
    payload = request.get_json(silent=True) or {}
    proposed_id = str(payload.get("id") or "")
    proposed_secret = str(payload.get("secret") or "")
    scope = request_scope()
    role = "host" if scope == "host" else "client"
    fallback = f"{HOST_NAME} 上的浏览器" if role == "host" else "移动设备"
    name = clean_display_name(payload.get("name"), fallback)
    kind = str(payload.get("kind") or "browser")[:20]
    remote_authorized = scope == "remote" and remote_credential_is_authorized(proposed_id, proposed_secret)
    paired_now = False

    if scope == "remote" and not remote_authorized:
        client_ip = request_client_ip()
        if not pairing_attempt_allowed(client_ip):
            return jsonify({"error": "配对尝试过于频繁，请一分钟后再试", "code_required": True}), 429
        supplied_code = re.sub(r"\D", "", str(payload.get("pairing_code") or ""))
        expected_code, _expires_at = current_pairing_code()
        if not supplied_code or not secrets.compare_digest(supplied_code, expected_code):
            return jsonify({"error": "请输入电脑端显示的六位配对码", "code_required": True}), 403
        paired_now = True

    if remote_authorized:
        device_id = proposed_id
    elif paired_now:
        device_id = uuid.uuid4().hex
    else:
        device_id = proposed_id if valid_credential(proposed_id) else uuid.uuid4().hex

    with devices_lock:
        existing = devices.get(device_id)
        if existing and existing["secret"] != proposed_secret:
            device_id = uuid.uuid4().hex
            existing = None
        secret = existing["secret"] if existing else (
            proposed_secret if valid_credential(proposed_secret) else uuid.uuid4().hex
        )
        devices[device_id] = {
            "id": device_id,
            "secret": secret,
            "name": name,
            "kind": kind,
            "role": role,
            "ip": request_client_ip(),
            "origin": scope,
            "last_seen": time.time(),
        }
    if paired_now:
        authorize_remote_device(device_id, secret, name, kind)
        rotate_pairing_code()
    return jsonify({"id": device_id, "secret": secret, "name": name, "kind": kind, "role": role, "origin": scope})


@app.post("/api/device/heartbeat")
def heartbeat():
    device, error = authenticate_device()
    if error:
        return error
    return jsonify({"ok": True, "role": device["role"]})


@app.patch("/api/device")
def rename_device():
    device, error = authenticate_device()
    if error:
        return error
    payload = request.get_json(silent=True) or {}
    name = clean_display_name(payload.get("name"), device["name"])
    with devices_lock:
        devices[device["id"]]["name"] = name
    if device.get("origin") == "remote":
        with remote_auth_lock:
            if device["id"] in remote_authorizations:
                remote_authorizations[device["id"]]["name"] = name
                save_remote_authorizations()
    return jsonify({"ok": True, "name": name})


@app.delete("/api/pairing")
def cancel_remote_pairing():
    device, error = authenticate_device()
    if error:
        return error
    if device.get("origin") != "remote":
        return jsonify({"error": "当前设备没有远程配对"}), 403

    with remote_auth_lock:
        remote_authorizations.pop(device["id"], None)
        save_remote_authorizations()
    with devices_lock:
        devices.pop(device["id"], None)
    return jsonify({"ok": True})


@app.get("/api/pairing")
def api_pairing():
    device, error = authenticate_device()
    if error:
        return error
    if device.get("role") != "host":
        return jsonify({"error": "只有电脑端可以查看配对码"}), 403
    code, expires_at = current_pairing_code()
    tunnel = tunnel_status()
    return jsonify({
        "code": code,
        "expires_in": max(0, int(expires_at - time.time())),
        "remote_url": tunnel.get("url") if tunnel else None,
    })


@app.post("/api/pairing/rotate")
def api_rotate_pairing():
    device, error = authenticate_device()
    if error:
        return error
    if device.get("role") != "host":
        return jsonify({"error": "只有电脑端可以刷新配对码"}), 403
    code, expires_at = rotate_pairing_code()
    return jsonify({"code": code, "expires_in": int(expires_at - time.time())})


@app.get("/api/devices")
def api_devices():
    current, error = authenticate_device()
    if error:
        return error
    cleanup_devices()
    targets = []
    if current["role"] != "host":
        targets.append({"id": "host", "name": HOST_NAME, "kind": "computer", "ip": local_ipv4_addresses()[0] if local_ipv4_addresses() else "", "role": "host"})
    with devices_lock:
        for item in devices.values():
            if item["id"] == current["id"] or item["role"] == "host":
                continue
            targets.append({key: item[key] for key in ("id", "name", "kind", "ip", "role")})
    return jsonify(targets)


@app.post("/api/transfers")
def create_transfer():
    sender, error = authenticate_device()
    if error:
        return error
    cleanup_upload_temps()
    target_id = str(request.form.get("target_id") or "")
    files = request.files.getlist("files")
    paths = request.form.getlist("paths")
    if not files:
        return jsonify({"error": "请先选择文件"}), 400

    cleanup_devices()
    if target_id == "host":
        target_name = HOST_NAME
    else:
        with devices_lock:
            target = devices.get(target_id)
            if not target or target["role"] == "host":
                return jsonify({"error": "目标设备已离线，请刷新设备列表"}), 409
            target_name = target["name"]

    transfer_id = uuid.uuid4().hex
    root = transfer_root(target_id, transfer_id)
    root.mkdir(parents=True, exist_ok=False)
    saved_files = []
    try:
        for index, uploaded in enumerate(files):
            original = uploaded.filename or f"文件-{index + 1}"
            requested_path = paths[index] if index < len(paths) else original
            relative = safe_relative_path(requested_path, original)
            destination = unique_path(root, relative)
            persist_uploaded_file(uploaded, destination)
            saved_files.append({
                "id": uuid.uuid4().hex,
                "name": destination.name,
                "path": destination.relative_to(root).as_posix(),
                "size": destination.stat().st_size,
            })
        metadata = {
            "id": transfer_id,
            "sender_id": sender["id"],
            "sender_name": sender["name"],
            "recipient_id": target_id,
            "recipient_name": target_name,
            "created_at": utc_now(),
            "total_size": sum(item["size"] for item in saved_files),
            "files": saved_files,
        }
        write_metadata(root, metadata)
        return jsonify(metadata), 201
    except Exception:
        shutil.rmtree(root, ignore_errors=True)
        raise


@app.get("/api/inbox")
def api_inbox():
    device, error = authenticate_device()
    if error:
        return error
    with storage_lock:
        return jsonify(inbox_for(recipient_for(device)))


@app.get("/api/transfers/<transfer_id>/files/<file_id>")
def download_file(transfer_id: str, file_id: str):
    device, error = authenticate_device()
    if error:
        return error
    with storage_lock:
        transfer = find_transfer(transfer_id)
        if not transfer or transfer.get("recipient_id") != recipient_for(device):
            return jsonify({"error": "文件不存在或无权访问"}), 404
        file_info = next((item for item in transfer.get("files", []) if item.get("id") == file_id), None)
        if not file_info:
            return jsonify({"error": "文件不存在"}), 404
        root = Path(transfer["_root"]).resolve()
        path = (root / file_info["path"]).resolve()
        if root not in path.parents or not path.is_file():
            return jsonify({"error": "文件已被移动或删除"}), 404
        return send_file(path, as_attachment=True, download_name=file_info["name"], conditional=True)


@app.delete("/api/transfers/<transfer_id>")
def delete_transfer(transfer_id: str):
    device, error = authenticate_device()
    if error:
        return error
    with storage_lock:
        transfer = find_transfer(transfer_id)
        if not transfer or transfer.get("recipient_id") != recipient_for(device):
            return jsonify({"error": "记录不存在或无权删除"}), 404
        shutil.rmtree(Path(transfer["_root"]), ignore_errors=False)
    return jsonify({"ok": True})


@app.errorhandler(RequestEntityTooLarge)
def too_large(_error):
    return jsonify({"error": "单次发送不能超过 8 GB"}), 413


@app.errorhandler(404)
def not_found(_error):
    if request.path.startswith("/api/"):
        return jsonify({"error": "接口不存在"}), 404
    return send_from_directory(FRONTEND_DIR, "index.html")


if __name__ == "__main__":
    urls = [f"http://{address}:{PORT}" for address in local_ipv4_addresses()]
    print("\n屿你桥已启动")
    print(f"电脑端：http://127.0.0.1:{PORT}")
    for url in urls:
        print(f"手机端：{url}")
    print(f"接收目录：{RECEIVE_DIR}\n")
    if os.environ.get("YUNI_BRIDGE_OPEN_BROWSER") == "1":
        threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{PORT}")).start()
    app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False, threaded=True)
