#!/usr/bin/env python3
"""Forge Playground backend — compile and run Forge programs on demand."""

import json
import os
import subprocess
import tempfile
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

DRIVER = str(Path.home() / "ws/forge/target/release/driver")
COMPILE_TIMEOUT = 30   # seconds
RUN_TIMEOUT = 8        # seconds


class Handler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(200)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            self._serve_file("index.html", "text/html; charset=utf-8")
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/api/run":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            try:
                data = json.loads(body)
            except json.JSONDecodeError:
                self._json({"success": False, "error": "invalid JSON"}, 400)
                return
            result = self._run_forge(data)
            self._json(result)
        else:
            self.send_response(404)
            self.end_headers()

    # ------------------------------------------------------------------ helpers

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self._cors()
        self.end_headers()
        self.wfile.write(body)

    def _serve_file(self, filename, mime):
        path = Path(__file__).parent / filename
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self._cors()
        self.end_headers()
        self.wfile.write(content)

    def _run_forge(self, data):
        code = data.get("code", "")
        target = data.get("target", "x86_64")
        if target not in ("x86_64", "aarch64"):
            target = "x86_64"

        with tempfile.TemporaryDirectory(prefix="forge_") as tmpdir:
            src = os.path.join(tmpdir, "prog.fg")
            out = os.path.join(tmpdir, "prog")

            with open(src, "w") as f:
                f.write(code)

            # Compile
            t0 = time.perf_counter()
            try:
                cr = subprocess.run(
                    [DRIVER, src, "-o", out, "--target", target],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT,
                )
            except subprocess.TimeoutExpired:
                return {"success": False, "phase": "compile",
                        "error": "Compilation timed out (30 s limit).",
                        "stdout": "", "stderr": "", "exit_code": -1,
                        "elapsed_ms": int((time.perf_counter() - t0) * 1000)}
            compile_ms = int((time.perf_counter() - t0) * 1000)

            if cr.returncode != 0:
                return {"success": False, "phase": "compile",
                        "error": cr.stderr or cr.stdout,
                        "stdout": "", "stderr": cr.stderr,
                        "exit_code": cr.returncode,
                        "elapsed_ms": compile_ms}

            # Run
            cmd = ["qemu-aarch64-static", out] if target == "aarch64" else [out]
            t1 = time.perf_counter()
            try:
                rr = subprocess.run(
                    cmd, capture_output=True, text=True, timeout=RUN_TIMEOUT,
                )
            except subprocess.TimeoutExpired:
                return {"success": False, "phase": "run",
                        "error": f"Execution timed out ({RUN_TIMEOUT} s limit).",
                        "stdout": "", "stderr": "", "exit_code": -1,
                        "compile_ms": compile_ms,
                        "elapsed_ms": int((time.perf_counter() - t0) * 1000)}
            except PermissionError:
                return {"success": False, "phase": "run",
                        "error": "Binary not executable (compile step may have failed silently).",
                        "stdout": "", "stderr": "", "exit_code": -1,
                        "compile_ms": compile_ms,
                        "elapsed_ms": int((time.perf_counter() - t0) * 1000)}

            total_ms = int((time.perf_counter() - t0) * 1000)
            return {
                "success": True,
                "stdout": rr.stdout,
                "stderr": rr.stderr,
                "exit_code": rr.returncode,
                "compile_ms": compile_ms,
                "elapsed_ms": total_ms,
            }

    def log_message(self, *_):  # suppress access log noise
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5173))
    server = HTTPServer(("0.0.0.0", port), Handler)
    print(f"\033[1;33m🔥 Forge Playground\033[0m  →  \033[1;36mhttp://localhost:{port}\033[0m\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
