"""Deterministic Quiz import for Markdown and Word documents."""

import io
import posixpath
import re
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree as ET

from judge.utils.quiz_paper import PaperError

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MAX_FILE = 10 * 1024 * 1024


def read_key(q, raw):
    kind = q["kind"]
    if kind in {"TG", "MT"}:
        result = {}
        for pair in raw.split(","):
            k, sep, v = (part.strip() for part in pair.strip().partition("="))
            if not sep or not k or not v or k in result:
                raise PaperError(
                    "Đáp án ghép/đúng-sai dùng dạng a=b, c=d; mỗi mã chỉ ghi một lần."
                )
            if kind == "TG":
                letters = {
                    "đ": True,
                    "d": True,
                    "true": True,
                    "s": False,
                    "false": False,
                }
                if v.casefold() not in letters:
                    raise PaperError("Đáp án đúng/sai phải là Đ hoặc S.")
                v = letters[v.casefold()]
            result[k] = v
        return result
    if kind in {"MC", "MA", "TF", "OR"}:
        keys = [x.strip() for x in raw.split(",") if x.strip()]
        if kind == "TF":
            return [
                {"đ": "true", "d": "true", "s": "false"}.get(k.casefold(), k)
                for k in keys
            ]
        return keys
    if kind in {"FB", "SA"}:
        return [
            [v.strip() for v in group.split(" / ") if v.strip()]
            for group in re.split(r"\s+;\s+", raw)
        ]
    return raw


def apply_key(data, value):
    index = {
        (s["id"], q["id"]): q
        for s in data["sections"]
        for g in s["groups"]
        for q in g["questions"]
    }
    seen = set()
    for n, line in enumerate(value.splitlines(), 1):
        line = line.strip().removeprefix("@answer ").strip()
        if not line or line.startswith(("#", "<!--")):
            continue
        line = line.strip("|").strip()
        if re.fullmatch(r"[-: |]+", line) or line.casefold() in {
            "mã câu | đáp án",
            "mã câu|đáp án",
        }:
            continue
        identifier, sep, answer = line.partition("|")
        pair = tuple(identifier.strip().split("/"))
        if not sep or pair not in index or pair in seen:
            raise PaperError(
                f"Bảng đáp án dòng {n}: mã phần/câu không có trong đề hoặc bị trùng."
            )
        seen.add(pair)
        index[pair]["key"] = read_key(index[pair], answer.strip())
    if not seen:
        raise PaperError("Bảng đáp án chưa có hàng nào. Dùng mã-phần/mã-câu | đáp án.")


def parse_markdown(source):
    data = {"sections": [], "scale10": False}
    section = group = q = None
    target = None
    lines = []
    fenced = False

    def flush():
        if target and lines:
            obj, key = target
            value = "\n".join(lines).strip()
            if value:
                obj[key] = "\n\n".join(v for v in [obj.get(key, ""), value] if v)
        lines.clear()

    for n, line in enumerate(source.splitlines(), 1):
        clean = line.strip()
        if clean.startswith(chr(96) * 3):
            fenced = not fenced
            if target:
                lines.append(line)
            continue
        marker = re.sub(r"^#{1,6}\s+", "", clean)
        m = re.fullmatch(r"@([a-z_]+)(?:\s+(.+))?", marker) if not fenced else None
        if not m:
            if target:
                lines.append(line)
            continue
        flush()
        command, value = m[1], (m[2] or "").strip()
        parts = [v.strip() for v in value.split("|", 2)]
        try:
            if command == "scale10" and not section:
                data["scale10"] = True
            elif command == "section" and len(parts) == 2:
                section = {"id": parts[0], "title": parts[1], "groups": []}
                data["sections"].append(section)
                group = q = None
                target = (section, "instructions")
            elif command == "group" and section and len(parts) in (1, 2):
                group = {
                    "id": parts[0],
                    "title": parts[1] if len(parts) == 2 else "",
                    "questions": [],
                }
                section["groups"].append(group)
                q = None
                target = (group, "prompt")
            elif command == "question" and section and len(parts) == 3:
                q = {"id": parts[0], "kind": parts[1].upper(), "points": parts[2]}
                if group is None or group.get("_automatic"):
                    group = {
                        "id": f"single_{len(section['groups']) + 1}",
                        "questions": [],
                        "_automatic": True,
                    }
                    section["groups"].append(group)
                group["questions"].append(q)
                target = (q, "body")
            elif command in {"option", "target"} and q and "|" in value:
                key, _, label = value.partition("|")
                entry = {"id": key.strip(), "text": label.strip()}
                q.setdefault(
                    "options" if command == "option" else "targets", []
                ).append(entry)
                target = (entry, "text")
            elif command == "answer" and q:
                q["key"] = read_key(q, value)
                target = None
            elif command == "explanation" and q:
                q["explanation"] = value
                target = (q, "explanation")
            elif command == "fixed" and (q or group):
                (q or group)["fixed"] = True
            elif command in {"shuffle", "shuffle_choices"} and section and not group:
                section[command] = True
            elif command == "tolerance" and q and q["kind"] == "NU":
                q[command] = value
            elif command == "decimals" and q and q["kind"] == "NU":
                q[command] = int(value)
            else:
                raise PaperError(f"Không nhận diện lệnh @{command} ở vị trí này.")
        except (ValueError, TypeError) as err:
            raise PaperError(f"Dòng {n}: {err}") from err
    flush()
    if fenced:
        raise PaperError("Khối Markdown ba dấu backtick chưa đóng.")
    if not data["sections"] or not any(s["groups"] for s in data["sections"]):
        raise PaperError("Không tìm thấy đề theo mẫu. Cần có @section và @question.")
    for s in data["sections"]:
        for g in s["groups"]:
            g.pop("_automatic", None)
    return data


def _math(node):
    tag = node.tag.removeprefix(M)

    def child(name):
        value = node.find(M + name)
        return _math(value) if value is not None else ""

    if tag in {"oMath", "oMathPara", "r", "e", "num", "den", "sup", "sub", "deg"}:
        if tag == "r":
            literals = {
                "≤": r"\le ",
                "≥": r"\ge ",
                "≠": r"\ne ",
                "×": r"\times ",
                "÷": r"\div ",
                "π": r"\pi ",
                "∞": r"\infty ",
                "−": "-",
            }
            return "".join(
                literals.get(c, c) for t in node.iter(M + "t") for c in (t.text or "")
            )
        return "".join(_math(n) for n in node)
    if tag.endswith("Pr"):
        return ""
    if tag == "f":
        return "\\frac{" + child("num") + "}{" + child("den") + "}"
    if tag in {"sSup", "sSub", "sSubSup"}:
        return (
            "{"
            + child("e")
            + "}"
            + ("_{" + child("sub") + "}" if tag != "sSup" else "")
            + ("^{" + child("sup") + "}" if tag != "sSub" else "")
        )
    if tag == "rad":
        degree = child("deg")
        return (
            "\\sqrt" + ("[" + degree + "]" if degree else "") + "{" + child("e") + "}"
        )
    raise PaperError("Công thức Word dùng cấu trúc chưa hỗ trợ.")


def _xml(archive, name):
    raw = archive.read(name)
    if b"<!DOCTYPE" in raw.upper():
        raise PaperError("Tài liệu Word không hợp lệ.")
    return ET.fromstring(raw)


def read_docx(raw, save_image):
    warnings = []
    image_urls = {}
    try:
        with ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            names = {i.filename for i in entries}
            if (
                len(entries) > 1500
                or sum(i.file_size for i in entries) > 40 * 1024 * 1024
            ):
                raise PaperError("Tài liệu Word vượt giới hạn khi giải nén.")
            doc = _xml(archive, "word/document.xml")
            rels_name = "word/_rels/document.xml.rels"
            links = (
                {
                    rel.get("Id"): rel.get("Target", "")
                    for rel in _xml(archive, rels_name)
                    if rel.get("TargetMode") != "External"
                }
                if rels_name in names
                else {}
            )

            def walk(node):
                if node.tag == W + "t":
                    return node.text or ""
                if node.tag == W + "tab":
                    return " "
                if node.tag in (W + "br", W + "cr"):
                    return "\n"
                if node.tag == W + "object":
                    warnings.append(
                        "Có công thức MathType hoặc đối tượng Word cần thay bằng LaTeX hoặc ảnh."
                    )
                    return "[CÔNG THỨC WORD CẦN SỬA]"
                if node.tag == W + "pict" or (
                    node.tag == W + "drawing" and not any(node.iter(A + "blip"))
                ):
                    warnings.append(
                        "Có hình hoặc biểu đồ Word cần chèn lại dưới dạng ảnh."
                    )
                    return "[ẢNH WORD CẦN SỬA]"
                if node.tag.startswith(M):
                    try:
                        return "$" + _math(node) + "$"
                    except PaperError:
                        warnings.append(
                            "Có công thức Word phức tạp cần thay bằng LaTeX hoặc ảnh."
                        )
                        return "[CÔNG THỨC WORD CẦN SỬA]"
                if node.tag == A + "blip":
                    path = posixpath.normpath(
                        posixpath.join("word", links.get(node.get(R + "embed"), ""))
                    )
                    if path.startswith("word/media/") and path in names:
                        if path not in image_urls:
                            image_urls[path] = save_image(archive.read(path))
                        return f"![Hình minh họa]({image_urls[path]})"
                    warnings.append("Có ảnh liên kết ngoài hoặc không đọc được.")
                    return "[ẢNH WORD CẦN SỬA]"
                return "".join(walk(child) for child in node)

            lines = []
            for item in doc.find(W + "body"):
                if item.tag == W + "p":
                    lines.append(walk(item))
                elif item.tag == W + "tbl":
                    rows = [
                        [
                            walk(cell).replace("\n", " ").replace("|", "\\|")
                            for cell in row.findall(W + "tc")
                        ]
                        for row in item.findall(W + "tr")
                    ]
                    if rows and rows[0]:
                        lines.append("| " + " | ".join(rows[0]) + " |")
                        lines.append("|" + "|".join("---" for _ in rows[0]) + "|")
                        lines.extend("| " + " | ".join(row) + " |" for row in rows[1:])
            return "\n".join(lines), list(dict.fromkeys(warnings))
    except (BadZipFile, KeyError, ET.ParseError, TypeError, RecursionError) as err:
        raise PaperError(
            "Không đọc được tệp .docx. Hãy lưu lại bằng định dạng Word .docx."
        ) from err


def read_source(name, raw, save_image):
    if len(raw) > MAX_FILE:
        raise PaperError("Tệp phải nhỏ hơn 10 MB.")
    ext = posixpath.splitext(name.lower())[1]
    if ext == ".docx":
        return read_docx(raw, save_image)
    if ext not in {".md", ".txt"}:
        raise PaperError("Chọn tệp .docx, .md hoặc .txt.")
    try:
        return raw.decode("utf-8-sig"), []
    except UnicodeDecodeError as err:
        raise PaperError("Tệp văn bản cần dùng mã hóa UTF-8.") from err
