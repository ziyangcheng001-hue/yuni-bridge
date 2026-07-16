#!/usr/bin/env python3
"""Start YuNi Bridge with an ephemeral Cloudflare Quick Tunnel."""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
STATE_FILE = RUNTIME_DIR / "tunnel.json"
LOG_FILE = RUNTIME_DIR / "cloudflared.log"
LOCAL_URL = "http://127.0.0.1:53317"
DEFAULT_CLOUDFLARED = Path(r"H:\yuni-cache\cloudflared\cloudflared.exe")
URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def api_request(path: str, method: str = "GET", payload: dict | None = None, headers: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        LOCAL_URL + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    with urllib.request.urlopen(request, timeout=3) as response:
        return json.loads(response.read().decode("utf-8"))


def server_ready() -> bool:
    try:
        status = api_request("/api/status")
        return status.get("version") == "2.0.0"
    except (OSError, ValueError, urllib.error.URLError):
        return False


def start_server() -> subprocess.Popen | None:
    if server_ready():
        try:
            api_request("/api/pairing", headers={"X-Device-ID": "invalid", "X-Device-Secret": "invalid"})
        except urllib.error.HTTPError as error:
            if error.code in {401, 403}:
                return None
        except urllib.error.URLError:
            pass
    process = subprocess.Popen(
        [sys.executable, str(ROOT / "backend" / "server.py")],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )
    for _ in range(40):
        if server_ready():
            return process
        if process.poll() is not None:
            break
        time.sleep(0.25)
    process.terminate()
    raise RuntimeError("本地服务启动失败，请先关闭占用 53317 端口的旧程序")


def pairing_code() -> str:
    identity = api_request("/api/device/register", method="POST", payload={"name": "远程启动器", "kind": "computer"})
    pairing = api_request(
        "/api/pairing",
        headers={"X-Device-ID": identity["id"], "X-Device-Secret": identity["secret"]},
    )
    return str(pairing["code"])


def write_state(url: str, process_id: int) -> None:
    RUNTIME_DIR.mkdir(exist_ok=True)
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(
        json.dumps({"url": url, "pid": process_id, "updated_at": time.time()}, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary.replace(STATE_FILE)


def clear_state() -> None:
    try:
        STATE_FILE.unlink()
    except FileNotFoundError:
        pass


def stream_output(process: subprocess.Popen, lines: queue.Queue) -> None:
    assert process.stdout is not None
    with LOG_FILE.open("a", encoding="utf-8") as log:
        for line in process.stdout:
            log.write(line)
            log.flush()
            lines.put(line)


def stop_process(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


def main() -> int:
    cloudflared = Path(os.environ.get("CLOUDFLARED_PATH", str(DEFAULT_CLOUDFLARED)))
    if not cloudflared.is_file():
        print(f"[错误] 找不到 cloudflared：{cloudflared}")
        return 1

    RUNTIME_DIR.mkdir(exist_ok=True)
    clear_state()
    server_process = None
    tunnel_process = None
    try:
        server_process = start_server()
        code = pairing_code()
        tunnel_process = subprocess.Popen(
            [str(cloudflared), "tunnel", "--url", LOCAL_URL, "--no-autoupdate"],
            cwd=ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
        lines: queue.Queue[str] = queue.Queue()
        threading.Thread(target=stream_output, args=(tunnel_process, lines), daemon=True).start()

        url = ""
        deadline = time.time() + 45
        while time.time() < deadline and tunnel_process.poll() is None:
            try:
                line = lines.get(timeout=0.5)
            except queue.Empty:
                continue
            match = URL_PATTERN.search(line)
            if match:
                url = match.group(0)
                break
        if not url:
            raise RuntimeError(f"未能创建公网隧道，请查看日志：{LOG_FILE}")

        write_state(url, tunnel_process.pid)
        print("\n屿你桥远程模式已启动")
        print(f"公网地址：{url}")
        print(f"配对码：  {code}")
        print("配对码为一次性，配对成功后电脑页面会显示新码。")
        print("关闭本窗口即可停止公网隧道。\n")
        if os.environ.get("YUNI_REMOTE_OPEN_BROWSER", "1") == "1":
            webbrowser.open(LOCAL_URL)

        while tunnel_process.poll() is None:
            write_state(url, tunnel_process.pid)
            time.sleep(5)
        raise RuntimeError("公网隧道意外退出")
    except KeyboardInterrupt:
        print("\n正在停止远程模式...")
        return 0
    except (RuntimeError, OSError, urllib.error.URLError) as error:
        print(f"\n[错误] {error}")
        return 1
    finally:
        clear_state()
        stop_process(tunnel_process)
        if server_process is not None:
            stop_process(server_process)


if __name__ == "__main__":
    raise SystemExit(main())
