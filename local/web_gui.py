#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


WORK_DIR = Path(__file__).resolve().parent
RUN_SCRIPT = WORK_DIR / "run.sh"
HOST = "127.0.0.1"
PORT = 8765


INDEX_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>YouTube Shorts Automation</title>
  <style>
    :root {
      color-scheme: light;
      --bg: #f7f7f5;
      --panel: #ffffff;
      --text: #1e2328;
      --muted: #626a73;
      --line: #d9ded7;
      --accent: #d92344;
      --accent-dark: #b81735;
      --ok: #227a4d;
      --warn: #9a5b00;
      --fail: #b3261e;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      background: var(--bg);
      color: var(--text);
      font-family: Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }
    .shell {
      display: grid;
      grid-template-rows: auto 1fr;
      min-height: 100vh;
    }
    header {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      padding: 18px 22px;
      border-bottom: 1px solid var(--line);
      background: var(--panel);
    }
    h1 {
      margin: 0;
      font-size: 20px;
      line-height: 1.2;
      letter-spacing: 0;
    }
    .status {
      margin-top: 6px;
      color: var(--muted);
      font-size: 13px;
    }
    .controls {
      display: flex;
      align-items: center;
      gap: 8px;
      flex-wrap: wrap;
      justify-content: flex-end;
    }
    button {
      border: 1px solid var(--line);
      background: #fff;
      color: var(--text);
      min-height: 38px;
      padding: 0 14px;
      border-radius: 6px;
      font-size: 14px;
      font-weight: 650;
      cursor: pointer;
    }
    button.primary {
      border-color: var(--accent);
      background: var(--accent);
      color: #fff;
    }
    button.primary:hover { background: var(--accent-dark); }
    button:disabled {
      opacity: .55;
      cursor: not-allowed;
    }
    main {
      padding: 18px 22px 22px;
      min-height: 0;
    }
    .log {
      width: 100%;
      height: calc(100vh - 122px);
      min-height: 360px;
      overflow: auto;
      border: 1px solid var(--line);
      border-radius: 8px;
      background: #101417;
      color: #e8ecef;
      padding: 16px;
      font: 13px/1.55 ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
      white-space: pre-wrap;
    }
    .ok { color: var(--ok); }
    .warn { color: var(--warn); }
    .fail { color: var(--fail); }
    @media (max-width: 640px) {
      header {
        align-items: stretch;
        flex-direction: column;
      }
      .controls { justify-content: stretch; }
      button { flex: 1; }
      main { padding: 12px; }
      .log { height: calc(100vh - 164px); }
    }
  </style>
</head>
<body>
  <div class="shell">
    <header>
      <div>
        <h1>YouTube Shorts Automation</h1>
        <div class="status" id="status">Idle</div>
      </div>
      <div class="controls">
        <button class="primary" id="upload">Upload</button>
        <button id="stop" disabled>Stop</button>
        <button id="clear">Clear</button>
      </div>
    </header>
    <main>
      <pre class="log" id="log"></pre>
    </main>
  </div>
  <script>
    const statusEl = document.getElementById("status");
    const logEl = document.getElementById("log");
    const uploadBtn = document.getElementById("upload");
    const stopBtn = document.getElementById("stop");
    const clearBtn = document.getElementById("clear");
    let seen = 0;
    let retryCount = 0;
    let refreshTimer = null;
    let inFlight = false;

    function setConnection(status, online) {
      statusEl.textContent = status;
      statusEl.dataset.connection = online ? "online" : "offline";
      uploadBtn.disabled = !online || uploadBtn.dataset.running === "true";
      stopBtn.disabled = !online || stopBtn.dataset.running !== "true";
    }

    async function fetchJson(path, options = {}) {
      const controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 12000);
      try {
        const res = await fetch(path, {
          cache: "no-store",
          signal: controller.signal,
          ...options,
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Request failed");
        return data;
      } finally {
        clearTimeout(timeout);
      }
    }

    async function post(path) {
      return fetchJson(path, { method: "POST" });
    }

    function render(data) {
      retryCount = 0;
      uploadBtn.dataset.running = data.running ? "true" : "false";
      stopBtn.dataset.running = data.running ? "true" : "false";
      statusEl.textContent = data.running ? "Running" : data.status;
      uploadBtn.disabled = data.running;
      stopBtn.disabled = !data.running;

      if (data.lines.length < seen) {
        seen = 0;
        logEl.textContent = "";
      }
      if (data.lines.length > seen) {
        logEl.textContent += data.lines.slice(seen).join("");
        seen = data.lines.length;
        logEl.scrollTop = logEl.scrollHeight;
      }
    }

    async function refresh() {
      if (inFlight) return scheduleRefresh(1500);
      inFlight = true;
      try {
        render(await fetchJson("/api/status"));
      } catch (err) {
        retryCount += 1;
        setConnection(`Reconnecting... attempt ${retryCount}`, false);
      } finally {
        inFlight = false;
        scheduleRefresh(retryCount ? Math.min(1000 + retryCount * 1000, 10000) : 1000);
      }
    }

    function scheduleRefresh(delay) {
      clearTimeout(refreshTimer);
      refreshTimer = setTimeout(refresh, delay);
    }

    uploadBtn.addEventListener("click", async () => {
      try {
        seen = 0;
        logEl.textContent = "";
        render(await post("/api/start"));
      } catch (err) {
        statusEl.textContent = err.message;
      }
    });

    stopBtn.addEventListener("click", async () => {
      try {
        render(await post("/api/stop"));
      } catch (err) {
        statusEl.textContent = err.message;
      }
    });

    clearBtn.addEventListener("click", async () => {
      try {
        await post("/api/clear");
        seen = 0;
        logEl.textContent = "";
        refresh();
      } catch (err) {
        setConnection("Reconnecting...", false);
      }
    });

    window.addEventListener("online", refresh);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refresh();
    });

    refresh();
  </script>
</body>
</html>
"""


class UploadState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.process: subprocess.Popen[str] | None = None
        self.lines: list[str] = []
        self.status = "Idle"
        self.updated_at = time.time()

    def snapshot(self) -> dict[str, object]:
        with self.lock:
            return {
                "running": self.process is not None,
                "status": self.status,
                "lines": list(self.lines),
                "updatedAt": self.updated_at,
            }

    def append(self, text: str) -> None:
        with self.lock:
            self.lines.append(text)
            self.updated_at = time.time()

    def set_status(self, status: str) -> None:
        with self.lock:
            self.status = status
            self.updated_at = time.time()


STATE = UploadState()


def command_env() -> dict[str, str]:
    env = os.environ.copy()
    path_parts = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
        env.get("PATH", ""),
    ]
    env["PATH"] = os.pathsep.join(part for part in path_parts if part)
    return env


def watch_process(process: subprocess.Popen[str]) -> None:
    assert process.stdout is not None
    for line in process.stdout:
        STATE.append(line)

    exit_code = process.wait()
    with STATE.lock:
        STATE.process = None
        STATE.status = "Done" if exit_code == 0 else f"Failed with exit code {exit_code}"
        STATE.lines.append("\nDone.\n" if exit_code == 0 else f"\nExited with code {exit_code}.\n")
        STATE.updated_at = time.time()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ShortsWebGui/1.0"

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path == "/":
            self.send_text(INDEX_HTML, "text/html; charset=utf-8")
            return
        if path == "/api/status":
            self.send_json(STATE.snapshot())
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/start":
            self.start_upload()
            return
        if path == "/api/stop":
            self.stop_upload()
            return
        if path == "/api/clear":
            with STATE.lock:
                if STATE.process is None:
                    STATE.lines.clear()
                    STATE.status = "Idle"
            self.send_json(STATE.snapshot())
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def start_upload(self) -> None:
        with STATE.lock:
            if STATE.process is not None:
                self.send_json(STATE.snapshot())
                return
            if not RUN_SCRIPT.exists():
                self.send_json({"error": f"Could not find {RUN_SCRIPT}"}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            STATE.lines.clear()
            STATE.lines.append(f"$ {RUN_SCRIPT}\n\n")
            STATE.status = "Running"

            kwargs: dict[str, object] = {}
            if os.name != "nt":
                kwargs["start_new_session"] = True
            try:
                process = subprocess.Popen(
                    [str(RUN_SCRIPT)],
                    cwd=WORK_DIR,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    env=command_env(),
                    **kwargs,
                )
            except OSError as exc:
                STATE.status = "Failed"
                STATE.lines.append(f"Could not start upload: {exc}\n")
                self.send_json(STATE.snapshot(), HTTPStatus.INTERNAL_SERVER_ERROR)
                return
            STATE.process = process

        threading.Thread(target=watch_process, args=(process,), daemon=True).start()
        self.send_json(STATE.snapshot())

    def stop_upload(self) -> None:
        with STATE.lock:
            process = STATE.process
            STATE.status = "Stopping" if process is not None else STATE.status
        if process is not None:
            try:
                if os.name != "nt":
                    os.killpg(process.pid, signal.SIGTERM)
                else:
                    process.terminate()
            except ProcessLookupError:
                pass
        self.send_json(STATE.snapshot())

    def send_text(self, text: str, content_type: str) -> None:
        body = text.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_json(self, data: dict[str, object], status: HTTPStatus = HTTPStatus.OK) -> None:
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, format: str, *args: object) -> None:
        return


def main() -> int:
    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer.daemon_threads = True
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Web GUI running at http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
