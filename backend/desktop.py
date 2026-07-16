#!/usr/bin/env python3
"""Windows desktop launcher for the bundled YuNi Bridge application."""

from __future__ import annotations

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from werkzeug.serving import make_server

import server


LOCAL_URL = f"http://127.0.0.1:{server.PORT}"
URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def cloudflared_path() -> Path | None:
    candidates = [
        Path(os.environ.get("CLOUDFLARED_PATH", "")),
        Path(getattr(sys, "_MEIPASS", "")) / "cloudflared.exe",
        Path(r"H:\yuni-cache\cloudflared\cloudflared.exe"),
    ]
    return next((path for path in candidates if path.is_file()), None)


def clear_tunnel_state() -> None:
    try:
        server.TUNNEL_STATE_FILE.unlink()
    except FileNotFoundError:
        pass


def write_tunnel_state(url: str, process_id: int) -> None:
    server.RUNTIME_DIR.mkdir(exist_ok=True)
    temporary = server.TUNNEL_STATE_FILE.with_suffix(".tmp")
    temporary.write_text(
        json.dumps({"url": url, "pid": process_id, "updated_at": time.time()}, ensure_ascii=False),
        encoding="utf-8",
    )
    temporary.replace(server.TUNNEL_STATE_FILE)


def stream_output(process: subprocess.Popen, lines: queue.Queue[str]) -> None:
    assert process.stdout is not None
    for line in process.stdout:
        lines.put(line)


def stop_process(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


def run_self_test() -> int:
    if not (server.FRONTEND_DIR / "index.html").is_file():
        raise RuntimeError("缺少网页资源")
    http_server = make_server("127.0.0.1", server.PORT, server.app, threaded=True)
    threading.Thread(target=http_server.serve_forever, daemon=True).start()
    try:
        with urllib.request.urlopen(f"{LOCAL_URL}/api/status", timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if payload.get("version") != "2.0.0":
            raise RuntimeError("服务状态校验失败")
        print("屿你桥 EXE 自检通过")
        return 0
    finally:
        http_server.shutdown()


def main() -> int:
    if "--self-test" in sys.argv:
        return run_self_test()
    clear_tunnel_state()
    tunnel_process = None
    tunnel_url = ""
    http_server = None
    try:
        http_server = make_server("0.0.0.0", server.PORT, server.app, threaded=True)
        threading.Thread(target=http_server.serve_forever, daemon=True).start()
        code, _expires_at = server.current_pairing_code()

        print("\n屿你桥电脑端已启动")
        print(f"本机地址：{LOCAL_URL}")
        for address in server.local_ipv4_addresses():
            print(f"局域网地址：http://{address}:{server.PORT}")

        cloudflared = cloudflared_path()
        if cloudflared:
            tunnel_process = subprocess.Popen(
                [str(cloudflared), "tunnel", "--url", LOCAL_URL, "--no-autoupdate"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=CREATE_NO_WINDOW,
            )
            lines: queue.Queue[str] = queue.Queue()
            threading.Thread(target=stream_output, args=(tunnel_process, lines), daemon=True).start()
            deadline = time.time() + 45
            while time.time() < deadline and tunnel_process.poll() is None:
                try:
                    match = URL_PATTERN.search(lines.get(timeout=0.5))
                except queue.Empty:
                    continue
                if match:
                    tunnel_url = match.group(0)
                    break
            if tunnel_url:
                write_tunnel_state(tunnel_url, tunnel_process.pid)
                print(f"公网地址：{tunnel_url}")
                print(f"配对码：  {code}")
            else:
                stop_process(tunnel_process)
                tunnel_process = None
                print("公网通道未建立，本机与局域网传输仍可使用。")
        else:
            print("未找到 cloudflared，本机与局域网传输仍可使用。")

        if os.environ.get("YUNI_BRIDGE_OPEN_BROWSER", "1") == "1":
            webbrowser.open(LOCAL_URL)

        print("关闭此窗口即可停止屿你桥。\n")
        while True:
            if tunnel_process and tunnel_process.poll() is not None:
                clear_tunnel_state()
                tunnel_process = None
                print("公网通道已停止，本机与局域网传输仍可使用。")
            if tunnel_process:
                write_tunnel_state(tunnel_url, tunnel_process.pid)
            time.sleep(5)
    except KeyboardInterrupt:
        return 0
    except OSError as error:
        print(f"启动失败：{error}")
        return 1
    finally:
        clear_tunnel_state()
        stop_process(tunnel_process)
        if http_server:
            http_server.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
