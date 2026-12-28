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

MAX_BODY = 40 * 1024 * 1024
MAX_PAGES = 120
MAX_PNG = 3 * 1024 * 1024
SECONDS = 30
SLOTS = threading.BoundedSemaphore(2)
PLAIN = re.compile(r"[A-Za-z0-9_-]{1,60}\.(?:png|jpg|sty|cls|clo|def|cfg|ldf)\Z")
PART = re.compile(r"[\w .,()+@-]{1,80}\Z")
KINDS = {*(".tex .sty .cls .clo .def .cfg .ldf .bib .bst .png .jpg .jpeg .pdf".split())}
ENGINES = {"pdflatex", "xelatex"}
SP_PER_BP = 65781.76
SMALL_PNG = 4 * 1024 * 1024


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
            if not PLAIN.fullmatch(name):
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


def safe_path(folder, name):
    parts = str(name).split("/")
    if (
        not 0 < len(parts) <= 8
        or any(not PART.fullmatch(p) or p.startswith(".") for p in parts)
        or Path(parts[-1]).suffix.lower() not in KINDS
        or (len(parts) == 1 and Path(parts[0]).stem.lower() == "texput")
    ):
        raise ValueError("path")
    return Path(folder, *parts)


def sync_map(folder):
    """Reduce SyncTeX to [page, file, line, x, top, bottom] boxes in PDF points."""
    import gzip

    path = Path(folder, "out.synctex.gz")
    if not path.exists():
        return [], []
    names, boxes, page = {}, {}, 0
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as stream:
        for count, line in enumerate(stream):
            if count > 3_000_000:
                break
            if line.startswith("Input:"):
                _, tag, name = line.rstrip("\n").split(":", 2)
                try:
                    inside = Path(name).resolve().relative_to(Path(folder).resolve())
                except ValueError:
                    continue
                names[tag] = inside.as_posix()
            elif line[0] == "{":
                page = int(line[1:] or 0)
            elif line[0] in "hxkg$(" and page:
                match = re.match(
                    r"[hxkg$(](\d+),(\d+)(?:,-?\d+)?:(-?\d+),(-?\d+)(?::(-?\d+),(-?\d+),(-?\d+))?",
                    line,
                )
                if not match or match[1] not in names:
                    continue
                x, y = int(match[3]) / SP_PER_BP, int(match[4]) / SP_PER_BP
                up = int(match[6] or 0) / SP_PER_BP
                down = int(match[7] or 0) / SP_PER_BP
                if up + down > 60:
                    continue
                key = (page, match[1], int(match[2]), round(y))
                old = boxes.get(key)
                top, bottom = y - max(up, 7), y + max(down, 2)
                boxes[key] = (
                    (x, top, bottom)
                    if old is None
                    else (min(x, old[0]), min(top, old[1]), max(bottom, old[2]))
                )
                if len(boxes) > 30000:
                    break
    order = sorted(names)
    index = {tag: i for i, tag in enumerate(order)}
    return [names[tag] for tag in order], [
        [page, index[tag], line, round(x, 1), round(top, 1), round(bottom, 1)]
        for (page, tag, line, _), (x, top, bottom) in boxes.items()
    ]


def build(request):
    """Compile a whole project into page pictures, a PDF and a source map."""
    engine = request.get("engine", "pdflatex")
    main = str(request.get("main", ""))
    files = request.get("files")
    if engine not in ENGINES or not isinstance(files, dict) or len(files) > 200:
        raise ValueError("project")
    dpi = max(72, min(150, int(request.get("dpi", 110))))
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        for name, content in files.items():
            path = safe_path(folder, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(base64.b64decode(content, validate=True))
        if main not in files or not main.lower().endswith(".tex"):
            raise ValueError("main")
        for name in files:
            Path(folder, name).parent.mkdir(parents=True, exist_ok=True)
        command = [
            engine,
            "-no-shell-escape",
            "-interaction=nonstopmode",
            "-file-line-error",
            "-synctex=1",
            "-jobname=out",
            main,
        ]
        log, status = "", 0
        for attempt in range(2):
            status = run(command, folder, SECONDS + 15)
            log_path = Path(folder, "out.log")
            if log_path.exists():
                log = log_path.read_text(encoding="utf-8", errors="replace")
            if status is None or not re.search(
                r"Rerun to get|undefined references|No file out\.toc", log
            ):
                break
            if (
                attempt == 0
                and Path(folder, "out.aux").exists()
                and b"\\bibdata" in Path(folder, "out.aux").read_bytes()[:200000]
            ):
                run(["bibtex", "out"], folder, 15)
        problems = []
        for match in re.finditer(r"^(?:\./)?([^\s:][^:\n]*?):(\d+): (.*)$", log, re.M):
            detail = re.search(
                r"^l\.\d+ (.*)$", log[match.end() : match.end() + 400], re.M
            )
            problems.append(
                {
                    "file": match[1][:150],
                    "line": int(match[2]),
                    "text": match[3][:240],
                    "near": (detail[1] if detail else "")[:120],
                    "level": "error",
                }
            )
        for match in re.finditer(
            r"^(LaTeX Warning: (?:Reference|Citation|File)[^\n]*|! LaTeX Error: File[^\n]*)",
            log,
            re.M,
        ):
            line = re.search(r"input line (\d+)", match[0])
            problems.append(
                {
                    "file": main,
                    "line": int(line[1]) if line else 0,
                    "text": match[0][:240],
                    "near": "",
                    "level": "warning",
                }
            )
        names, boxes = sync_map(folder)
        pages, sizes, pdf = [], [], b""
        out = Path(folder, "out.pdf")
        if out.exists():
            if out.stat().st_size <= 25_000_000:
                pdf = out.read_bytes()
            info = subprocess.run(
                ["pdfinfo", "-l", "60", "out.pdf"],
                cwd=folder,
                capture_output=True,
                timeout=20,
            ).stdout.decode(errors="replace")
            sizes = [
                [float(w), float(h)]
                for w, h in re.findall(r"Page\s+\d+ size:\s+([\d.]+) x ([\d.]+)", info)
            ]
            run(
                ["pdftoppm", "-png", "-r", str(dpi), "-l", "60", "out.pdf", "page"],
                folder,
                40,
            )
            for path in sorted(
                Path(folder).glob("page-*.png"),
                key=lambda p: int(p.stem.split("-")[1]),
            ):
                raw = path.read_bytes() if path.stat().st_size <= SMALL_PNG else b""
                pages.append(base64.b64encode(raw).decode())
        return {
            "pages": pages if request.get("want") != "pdf" else [],
            "sizes": sizes,
            "pdf": (
                base64.b64encode(pdf).decode() if request.get("want") in {"pdf", "both"} else ""
            ),
            "problems": problems[:120],
            "files": names,
            "boxes": boxes,
            "timeout": status is None,
            "log": log[-12000:],
        }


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
            data = json.loads(body)
            self.reply(
                200, build(data) if data.get("mode") == "project" else render(data)
            )
        except Exception as error:
            self.reply(400, {"error": type(error).__name__})
        finally:
            SLOTS.release()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
