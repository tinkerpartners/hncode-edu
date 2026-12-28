"""Find TikZ drawings in an imported project and render them in the TeX service.

HNCode never runs TeX itself. The service compiles the project once, so that a
drawing sees the macros, styles and colours defined earlier in the document.
"""

import base64
import os
import re

import requests

from judge.utils.quiz_paper import PaperError

MARK = re.compile(r"\[HÌNH TIKZ ([a-z0-9]{4}-\d{1,3})\]")
MAX_DRAWINGS = 120
COMMAND = re.compile(r"\\([A-Za-z]+)")
TOKEN = re.compile("\x01\\d+\x02")


def service_url():
    from django.conf import settings

    return getattr(settings, "QUIZ_TIKZ_URL", "") or os.environ.get("QUIZ_TIKZ_URL", "")


def _group(text, start, opening="{", closing="}"):
    from judge.utils.quiz_latex_import import group_at

    return group_at(text, start, opening, closing)


def _skip(text, at):
    while at < len(text) and text[at].isspace():
        at += 1
    return at


def scan(source, start=0):
    """Return drawing spans and the spans of macros that draw.

    Line tokens of the importer are blanked so that every offset stays valid.
    """
    text = TOKEN.sub(lambda m: " " * len(m[0]), source)
    macros, drawings, hidden = {}, [], []
    at = start
    while match := COMMAND.search(text, at):
        name, at = match[1], match.end()
        try:
            if name in {"newcommand", "renewcommand", "providecommand"}:
                head = re.compile(
                    r"\*?\s*(?:\{\s*\\([A-Za-z]+)\s*\}|\\([A-Za-z]+))\s*(?:\[(\d)\])?\s*(?:\[[^\]]*\])?"
                ).match(text, at)
                if not head:
                    continue
                body, end = _group(text, head.end())
                if re.search(r"\\begin\{tikzpicture\}|\\tikz(?![A-Za-z])", body):
                    macros[head[1] or head[2]] = int(head[3] or 0)
                    hidden.append((match.start(), end))
                at = end
            elif name in {"def", "gdef", "edef", "xdef"}:
                head = re.compile(r"\s*\\([A-Za-z]+)((?:#\d)*)").match(text, at)
                if not head:
                    continue
                body, end = _group(text, head.end())
                if re.search(r"\\begin\{tikzpicture\}|\\tikz(?![A-Za-z])", body):
                    macros[head[1]] = len(head[2]) // 2
                    hidden.append((match.start(), end))
                at = end
            elif name == "begin" and text.startswith("{tikzpicture}", at):
                depth, end = 1, at
                while depth:
                    step = re.compile(r"\\(begin|end)\{tikzpicture\}").search(text, end)
                    if not step:
                        raise PaperError("tikzpicture")
                    depth += 1 if step[1] == "begin" else -1
                    end = step.end()
                drawings.append((match.start(), end))
                at = end
            elif name == "tikz":
                end = _skip(text, at)
                if text[end : end + 1] == "[":
                    _, end = _group(text, end, "[", "]")
                end = _skip(text, end)
                if text[end : end + 1] == "{":
                    _, end = _group(text, end)
                else:
                    end = text.index(";", end) + 1
                drawings.append((match.start(), end))
                at = end
            elif name in macros:
                end = at
                for _ in range(macros[name]):
                    _, end = _group(text, end)
                drawings.append((match.start(), end))
                at = end
        except (PaperError, ValueError):
            continue
    return drawings, hidden


def clean(text):
    return TOKEN.sub("", text)


def document(source, drawings, codes):
    """Build one TeX file whose pages are the requested drawings, in order.

    ``codes`` maps the index of a wanted drawing to its (possibly edited) code.
    Returns the file and the line range of every wanted drawing.
    """
    opening = re.search(r"\\begin\{document\}", source)
    preamble = clean(source[: opening.start()]) if opening else ""
    begin = opening.end() if opening else 0
    closing = source.find(r"\end{document}", begin)
    stop = closing if closing >= 0 else len(source)
    preamble = re.sub(r"\\documentclass\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}", "", preamble)
    boxes = re.findall(
        r"\\newtcolorbox(?:\[[^\]]*\])?\{([A-Za-z]+)\}(?:\[(\d)\])?(\[[^\]]*\])?",
        preamble,
    )
    head = [
        r"\documentclass{article}",
        preamble,
        r"\usepackage{amsmath,amssymb,xcolor,graphicx,tikz,etoolbox}",
        r"\usepackage[active,tightpage,pdftex]{preview}",
        r"\setlength\PreviewBorder{4pt}",
        r"\newenvironment{quizdraw}{}{}",
        r"\PreviewEnvironment{quizdraw}",
        r"\providecommand{\faPencilSquareO}{}",
        r"\makeatletter\@ifundefined{tcolorbox}{\newenvironment{tcolorbox}[1][]{}{}}"
        r"{\renewenvironment{tcolorbox}[1][]{}{}}\makeatother",
    ]
    for name, count, optional in boxes:
        arguments = (f"[{count}]" if count else "") + (optional or "")
        head.append(rf"\renewenvironment{{{name}}}{arguments}{{}}{{}}")
    head.append(r"\begin{document}")
    parts, at, output = [], begin, "\n".join(head) + "\n"
    ranges = {}

    def text(piece):
        # Pictures outside drawings are not needed and may be missing here.
        return re.sub(
            r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}", "", clean(piece)
        )

    for index, (first, last) in enumerate(drawings):
        if first < begin or first >= stop:
            continue
        output += text(source[at:first])
        at = last
        code = codes.get(index)
        if code is None:
            output += clean(source[first:last])
            continue
        output += "\n"
        line = output.count("\n") + 1
        output += "\\begin{quizdraw}" + code + "\\end{quizdraw}\n"
        ranges[index] = (line, output.count("\n"))
        parts.append(index)
    output += text(source[at:stop]) + "\n\\end{document}\n"
    return output, ranges, parts


def compile_pages(tex, files=None):
    url = service_url()
    if not url:
        raise PaperError(
            "Máy chủ chưa bật dịch vụ dựng hình. Chụp hình từ PDF và dán vào chỗ đánh dấu."
        )
    try:
        response = requests.post(
            url, json={"tex": tex, "files": files or {}}, timeout=(5, 110)
        )
        data = response.json()
    except (requests.RequestException, ValueError) as error:
        raise PaperError("Dịch vụ dựng hình chưa phản hồi. Thử lại sau.") from error
    if response.status_code != 200:
        raise PaperError("Dịch vụ dựng hình đang bận hoặc từ chối nội dung này.")
    pages = [base64.b64decode(page) for page in data.get("pages", [])]
    return pages, data.get("errors", []), bool(data.get("timeout"))


def render(source, drawings, codes, files=None):
    """Render the wanted drawings. Returns (images, problems) by index."""
    images, problems = {}, {}
    wanted = dict(codes)
    for attempt in range(2):
        if not wanted:
            break
        tex, ranges, order = document(source, drawings, wanted)
        pages, errors, stopped = compile_pages(tex, files)
        broken = {}
        for error in errors:
            for index, (first, last) in ranges.items():
                if first <= error["line"] <= last:
                    broken.setdefault(index, error["text"])
        if len(pages) == len(order):
            for index, page in zip(order, pages):
                if index in broken or not page:
                    problems[index] = broken.get(index, "Hình quá lớn.")
                else:
                    images[index] = page
            break
        # The run stopped early: set the drawings with errors aside, then retry.
        if attempt or not broken:
            reason = (
                "Dựng quá thời gian cho phép."
                if stopped
                else "TeX dừng giữa chừng. Kiểm tra mã hình và macro."
            )
            for index, page in zip(order, pages):
                if index not in broken and page:
                    images[index] = page
            for index in order:
                if index not in images:
                    problems[index] = broken.get(index, reason)
            break
        problems.update(broken)
        for index in broken:
            wanted.pop(index)
            drawings = list(drawings)
        codes_left = wanted
        source, drawings = _without(source, drawings, broken)
        wanted = codes_left
    return images, problems


def _without(source, drawings, broken):
    """Blank failing drawings while keeping the numbering of the others."""
    text = list(source)
    for index in broken:
        first, last = drawings[index]
        text[first:last] = [" "] * (last - first)
    return "".join(text), drawings


def build_project(main, files, engine, want=""):
    """Compile a whole project. ``files`` maps a path to bytes."""
    url = service_url()
    if not url:
        raise PaperError("Máy chủ chưa bật dịch vụ biên dịch LaTeX.")
    try:
        response = requests.post(
            url,
            json={
                "mode": "project",
                "main": main,
                "engine": engine,
                "want": want,
                "files": {
                    name: base64.b64encode(raw).decode() for name, raw in files.items()
                },
            },
            timeout=(5, 150),
        )
        data = response.json()
    except (requests.RequestException, ValueError) as error:
        raise PaperError("Dịch vụ biên dịch chưa phản hồi. Thử lại sau.") from error
    if response.status_code != 200 or not isinstance(data.get("pages"), list):
        raise PaperError(
            "Dịch vụ biên dịch từ chối project. Kiểm tra tên tệp và dung lượng ảnh."
        )
    return data
