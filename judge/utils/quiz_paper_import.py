"""Deterministic Quiz import for Markdown and Word documents."""

import io
import posixpath
import re
import unicodedata
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree as ET

from judge.utils.quiz_paper import MAX_QUESTIONS, PaperError

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MAX_FILE = 10 * 1024 * 1024
QUESTION_LINE = re.compile(r"^(?:câu|question)\s+([0-9]{1,5})\s*[.)\-–:]\s*(.*)$", re.I)
PART_LINE = re.compile(r"^phần\s+([a-z0-9]+)\s*[.)\-–:]\s*(.*)$", re.I)
OPTION_LINE = re.compile(r"^([a-zA-Z])[.)]\s+(.+)$")
TARGET_LINE = re.compile(r"^đích\s+([a-zA-Z])[.)\-:]\s*(.+)$", re.I)
FIELD_LINE = re.compile(
    r"^(loại|đáp án|answer|điểm|giải thích|lời giải|lĩnh vực|môn|kiến thức|chủ đề|thẻ|tag)\s*:\s*(.*)$",
    re.I,
)
SIMPLE_TYPES = {
    "chọn một": "MC",
    "trắc nghiệm": "MC",
    "chọn nhiều": "MA",
    "đúng/sai": "TF",
    "đúng sai": "TF",
    "cụm đúng/sai": "TG",
    "cụm đúng sai": "TG",
    "trả lời ngắn": "SA",
    "điền khuyết": "FB",
    "điền vào chỗ trống": "FB",
    "đáp số": "NU",
    "ghép cặp": "MT",
    "nối cặp": "MT",
    "sắp xếp": "OR",
    "tự luận": "ES",
}
TRUE_FALSE = {
    "đ": "true",
    "d": "true",
    "đúng": "true",
    "true": "true",
    "s": "false",
    "sai": "false",
    "false": "false",
}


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
                if v.casefold() not in TRUE_FALSE:
                    raise PaperError("Đáp án đúng/sai phải là Đ hoặc S.")
                v = TRUE_FALSE[v.casefold()] == "true"
            result[k] = v
        return result
    if kind in {"MC", "MA", "TF", "OR"}:
        keys = [x.strip() for x in raw.split(",") if x.strip()]
        if kind == "TF":
            return [TRUE_FALSE.get(k.casefold(), k) for k in keys]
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
    by_question = {}
    for pair in index:
        by_question.setdefault(pair[1].casefold(), []).append(pair)
    by_pair = {(s.casefold(), q.casefold()): (s, q) for s, q in index}
    for n, line in enumerate(value.splitlines(), 1):
        line = line.strip().removeprefix("@answer ").strip()
        if not line or line.startswith(("#", "<!--")):
            continue
        line = line.strip("|").strip()
        if re.fullmatch(r"[-: |]+", line) or line.casefold() in {
            "mã câu | đáp án",
            "mã câu|đáp án",
            "câu | đáp án",
            "câu|đáp án",
        }:
            continue
        identifier, sep, answer = line.partition("|")
        if not sep:
            numbered = re.fullmatch(r"(?:câu\s+)?(\d+)[.)\-:]?\s+(.+)", line, re.I)
            if numbered:
                identifier, answer = numbered.groups()
        fields = [
            re.sub(r"^câu\s+", "", part.strip(), flags=re.I)
            for part in identifier.split("/")
        ]
        parts = [part.casefold() for part in fields]
        if len(parts) == 1:
            matches = by_question.get(parts[0], [])
            if len(matches) > 1:
                raise PaperError(
                    f"Bảng đáp án dòng {n}: câu {identifier.strip()} xuất hiện ở nhiều phần. Thêm mã phần trước số câu."
                )
            pair = matches[0] if matches else None
        else:
            pair = (
                tuple(fields) if tuple(fields) in index else by_pair.get(tuple(parts))
            )
        if not pair or not answer.strip() or pair in seen:
            raise PaperError(
                f"Bảng đáp án dòng {n}: mã phần/câu không có trong đề hoặc bị trùng."
            )
        seen.add(pair)
        set_answer_key(index[pair], answer.strip())
    if not seen:
        raise PaperError("Bảng đáp án chưa có hàng nào. Dùng mã-phần/mã-câu | đáp án.")


def _simple_key(question, value):
    if question["kind"] in {"MC", "MA", "OR"}:
        return ",".join(
            v.strip().rstrip(".)").lower()
            for v in re.split(r"[,;]|\s+và\s+", value, flags=re.I)
        )
    if question["kind"] in {"TG", "MT"}:
        return value.lower()
    return value


def set_answer_key(question, value, normalize_letters=False):
    if question.get("_plain"):
        value = _simple_key(question, value)
        if question.get("_infer_choice") and "," in value:
            question["kind"] = "MA"
    key = read_key(question, value)
    kind = question["kind"]
    if normalize_letters and kind in {"MC", "MA", "OR", "TG", "MT"}:

        def canonical(raw, field):
            ids = [option["id"] for option in question.get(field, [])]
            matches = [item for item in ids if item.casefold() == raw.casefold()]
            return matches[0] if raw not in ids and len(matches) == 1 else raw

        if kind in {"MC", "MA", "OR"}:
            key = [canonical(raw, "options") for raw in key]
        else:
            key = {
                canonical(raw, "options"): (
                    canonical(value, "targets") if kind == "MT" else value
                )
                for raw, value in key.items()
            }
    question["key"] = key


def format_key(question):
    value = question.get("key")
    if value is None:
        return ""
    kind = question.get("kind")
    if isinstance(value, dict):
        return ", ".join(
            f"{key}={'Đ' if answer else 'S'}" if kind == "TG" else f"{key}={answer}"
            for key, answer in value.items()
        )
    if isinstance(value, list):
        if kind in {"SA", "FB"}:
            return " ; ".join(
                " / ".join(map(str, group)) if isinstance(group, list) else str(group)
                for group in value
            )
        if kind == "TF":
            return ", ".join(
                {"true": "Đúng", "false": "Sai"}.get(str(answer), str(answer))
                for answer in value
            )
        return ", ".join(map(str, value))
    return str(value)


def parse_plain(source):
    sections = []
    section = group = question = target = None
    fenced = False
    count = 0

    def add_part(part_id, title):
        entry = {"id": part_id, "title": title, "groups": []}
        sections.append(entry)
        return entry

    def finish():
        if not question:
            return
        answer = question.pop("_answer", None)
        kind = question.get("kind")
        if not kind:
            kind = "SA"
            if question.get("options"):
                kind = (
                    "MA"
                    if answer
                    and len(re.split(r"[,;]|\s+và\s+", answer, flags=re.I)) > 1
                    else "MC"
                )
                question["_infer_choice"] = True
            question["kind"] = kind
        if answer:
            question["key"] = read_key(question, _simple_key(question, answer))

    for lineno, line in enumerate(source.splitlines(), 1):
        marker = re.sub(r"^#{1,6}\s+", "", unicodedata.normalize("NFC", line.strip()))
        marker = re.sub(r"^\*\*([^*]+?[:.)])\*\*\s*", r"\1 ", marker).strip()
        if marker.startswith("```"):
            fenced = not fenced
        if fenced or marker.startswith("```"):
            if target:
                record, field = target
                record[field] = record[field] + "\n" + line
            continue
        part = PART_LINE.fullmatch(marker)
        start = QUESTION_LINE.fullmatch(marker)
        beginning = re.match(r"^ngữ liệu\s*:\s*(.*)$", marker, re.I)
        try:
            if part:
                finish()
                if any(s["id"].casefold() == part[1].casefold() for s in sections):
                    raise PaperError(f"Mã phần {part[1]} bị trùng.")
                section = add_part(part[1], part[2] or f"Phần {part[1]}")
                group = question = target = None
            elif beginning:
                finish()
                section = section or add_part("I", "Phần 1")
                group = {
                    "id": f"g{len(section['groups']) + 1}",
                    "prompt": beginning[1],
                    "questions": [],
                }
                section["groups"].append(group)
                question = None
                target = (group, "prompt")
            elif marker.casefold() == "hết ngữ liệu":
                finish()
                group = question = target = None
            elif start:
                finish()
                count += 1
                if count > MAX_QUESTIONS:
                    raise PaperError(f"Mỗi tệp nhập tối đa {MAX_QUESTIONS} câu.")
                section = section or add_part("I", "Phần 1")
                qid = str(int(start[1]))
                if any(
                    q["id"] == qid for g in section["groups"] for q in g["questions"]
                ):
                    raise PaperError(f"Câu {qid} bị trùng trong phần {section['id']}.")
                question = {"id": qid, "body": start[2], "points": "1", "_plain": True}
                if group is None:
                    section["groups"].append(
                        {
                            "id": f"g{len(section['groups']) + 1}",
                            "questions": [question],
                        }
                    )
                else:
                    group["questions"].append(question)
                target = (question, "body")
            elif question and (field := FIELD_LINE.fullmatch(marker)):
                name, value = field[1].casefold(), field[2]
                target = None
                if name == "loại":
                    label = re.sub(r"\s*/\s*", "/", " ".join(value.casefold().split()))
                    kind = SIMPLE_TYPES.get(label, value.upper())
                    if kind not in SIMPLE_TYPES.values():
                        raise PaperError(f"Dạng câu hỏi chưa được nhận diện: {value}.")
                    question["kind"] = kind
                elif name in {"đáp án", "answer"}:
                    question["_answer"] = value
                elif name == "điểm":
                    question["points"] = value
                elif name in {"giải thích", "lời giải"}:
                    question["explanation"] = value
                    target = (question, "explanation")
                else:
                    key = {
                        "lĩnh vực": "subject",
                        "môn": "subject",
                        "kiến thức": "topic",
                        "chủ đề": "topic",
                        "thẻ": "tags",
                        "tag": "tags",
                    }[name]
                    question[key] = value
            elif (
                question
                and (not target or target[1] != "explanation")
                and (
                    option := TARGET_LINE.fullmatch(marker)
                    or OPTION_LINE.fullmatch(marker)
                )
            ):
                entry = {"id": option[1].lower(), "text": option[2]}
                key = "targets" if TARGET_LINE.fullmatch(marker) else "options"
                question.setdefault(key, []).append(entry)
                target = (entry, "text")
            elif target:
                record, field = target
                record[field] = record[field] + "\n" + line
        except PaperError as err:
            raise PaperError(f"Dòng {lineno}: {err}") from err
    finish()
    if fenced:
        raise PaperError("Khối Markdown ba dấu backtick chưa đóng.")
    if not sections or not any(g["questions"] for s in sections for g in s["groups"]):
        raise PaperError(
            "Không tìm thấy đề theo mẫu. Bắt đầu bằng “Câu 1. Nội dung” hoặc dùng mẫu nâng cao."
        )
    return {"sections": sections, "scale10": False}


def parse_markdown(source):
    fenced = False
    advanced = False
    for line in source.splitlines():
        marker = re.sub(r"^#{1,6}\s+", "", line.strip())
        if marker.startswith("```"):
            fenced = not fenced
        if not fenced and re.match(r"@(?:section|question|scale10)\b", marker):
            advanced = True
            break
        if not fenced and (QUESTION_LINE.match(marker) or PART_LINE.match(marker)):
            break
    if not advanced:
        return parse_plain(source)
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


def read_source(name, raw, save_image, main=None):
    if len(raw) > MAX_FILE:
        raise PaperError("Tệp phải nhỏ hơn 10 MB.")
    ext = posixpath.splitext(name.lower())[1]
    if ext in {".tex", ".zip"}:
        from judge.utils.quiz_latex_import import read_latex

        return read_latex(name, raw, save_image, main)
    if ext == ".docx":
        return read_docx(raw, save_image)
    if ext not in {".md", ".txt"}:
        raise PaperError("Chọn tệp .docx, .md, .txt, .tex hoặc ZIP project.")
    try:
        return raw.decode("utf-8-sig"), []
    except UnicodeDecodeError as err:
        raise PaperError("Tệp văn bản cần dùng mã hóa UTF-8.") from err
