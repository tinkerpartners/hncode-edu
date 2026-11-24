"""Compile one TeX document into PNG pages inside a locked-down container.

The container has no network route out, no volumes and no secrets. TeX runs
without shell escape, reads only its own directory, and is stopped by CPU,
memory, file-size and wall-clock limits.
"""

import base64
import json
import os
import re
import resource
import signal
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 12 * 1024 * 1024
MAX_PAGES = 120
MAX_PNG = 3 * 1024 * 1024
SECONDS = 30
SLOTS = threading.BoundedSemaphore(2)
NAME = re.compile(r"[A-Za-z0-9_-]{1,40}\.(?:png|jpg)\Z")


def limits():
    resource.setrlimit(resource.RLIMIT_CPU, (SECONDS, SECONDS))
    resource.setrlimit(resource.RLIMIT_AS, (1_200_000_000, 1_200_000_000))
    resource.setrlimit(resource.RLIMIT_FSIZE, (60_000_000, 60_000_000))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def run(command, folder, seconds):
    process = subprocess.Popen(
        command,
        cwd=folder,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        preexec_fn=limits,
        start_new_session=True,
        env={
            "PATH": "/usr/bin:/bin",
            "HOME": folder,
            "TEXMFVAR": "/tmp/texmf",
            "openin_any": "p",
            "openout_any": "p",
            "shell_escape": "f",
        },
    )
    try:
        return process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        return None


def installed(match):
    """Drop packages that are not in the image instead of failing the document."""
    kept = []
    for name in match[2].split(","):
        name = name.strip()
        if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", name):
            continue
        found = subprocess.run(
            ["kpsewhich", name + ".sty"], capture_output=True, timeout=10
        )
        if found.stdout.strip():
            kept.append(name)
    return f"\\usepackage{match[1] or ''}{{{','.join(kept)}}}" if kept else ""


def render(request):
    tex = request["tex"]
    dpi = max(72, min(300, int(request.get("dpi", 160))))
    if not isinstance(tex, str) or len(tex) > 2_000_000:
        raise ValueError("tex")
    tex = re.sub(r"\\usepackage\s*(\[[^\]]*\])?\s*\{([^{}]*)\}", installed, tex)
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        for name, content in (request.get("files") or {}).items():
            if not NAME.fullmatch(name):
                raise ValueError("file")
            Path(folder, name).write_bytes(base64.b64decode(content, validate=True))
        Path(folder, "main.tex").write_text(tex, encoding="utf-8")
        status = run(
            [
                "pdflatex",
                "-no-shell-escape",
                "-interaction=nonstopmode",
                "-file-line-error",
                "main.tex",
            ],
            folder,
            SECONDS + 5,
        )
        log_path = Path(folder, "main.log")
        log = (
            log_path.read_text(encoding="utf-8", errors="replace")
            if log_path.exists()
            else ""
        )
        errors = [
            {"line": int(m[1]), "text": m[2][:200]}
            for m in re.finditer(r"^\./main\.tex:(\d+): (.*)$", log, re.M)
        ][:200]
        pages = []
        if Path(folder, "main.pdf").exists():
            run(
                [
                    "pdftoppm",
                    "-png",
                    "-r",
                    str(dpi),
                    "-l",
                    str(MAX_PAGES),
                    "main.pdf",
                    "page",
                ],
                folder,
                40,
            )
            for path in sorted(
                Path(folder).glob("page-*.png"),
                key=lambda p: int(p.stem.split("-")[1]),
            ):
                raw = path.read_bytes() if path.stat().st_size <= MAX_PNG else b""
                pages.append(base64.b64encode(raw).decode())
        return {"pages": pages, "errors": errors, "timeout": status is None}


class Handler(BaseHTTPRequestHandler):
    timeout = 100

    def reply(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.reply(200, {"ok": True})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not 0 < length <= MAX_BODY:
            return self.reply(413, {"error": "size"})
        body = self.rfile.read(length)
        if not SLOTS.acquire(timeout=20):
            return self.reply(503, {"error": "busy"})
        try:
            self.reply(200, render(json.loads(body)))
        except Exception as error:
            self.reply(400, {"error": type(error).__name__})
        finally:
            SLOTS.release()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
