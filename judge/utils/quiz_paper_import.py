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
QUESTION_LINE = re.compile(
    r"^(?:câu|question)\s+([0-9]{1,5})\s*(?:[(\[]([^()\[\]]{1,40})[)\]]\s*)?[.)\-–:]\s*(.*)$",
    re.I,
)
# "Câu 1 (0,25 điểm) nội dung" has no separator after the score.
SCORED_LINE = re.compile(
    r"^(?:câu|question)\s+([0-9]{1,5})\s*[(\[]\s*([0-9.,]+\s*(?:điểm|đ|points?|pts?))\s*[)\]]\s*(.*)$",
    re.I,
)
BARE_LINE = re.compile(r"^(?:câu|question)\s+([0-9]{1,5})()()$", re.I)
SCORE_LABEL = re.compile(r"([0-9]+(?:[.,][0-9]+)?)\s*(?:điểm|đ|points?|pts?)\.?", re.I)
LEADING_SCORE = re.compile(
    r"^[(\[]\s*([0-9]+(?:[.,][0-9]+)?)\s*(?:điểm|đ|points?|pts?)\s*[)\]]\s*[.:]?\s*",
    re.I,
)
# Private-use mark the Word reader puts before an underlined option letter.
MARKED = "\ue000"
INLINE_OPTION = re.compile(r"(?:^|(?<=\s))([*#\ue000]?)([A-H])[.)]\s*(?=\S)")
END_LINE = re.compile(r"^[-–—_.\s*]*(?:hết|the end)[-–—_.\s*]*$", re.I)
KEY_HEADING = re.compile(
    r"^(?:bảng\s+)?(?:đáp án|answer key)(?:\s+(?:đề|chi tiết|tham khảo).*)?\s*:?$", re.I
)
SOLUTION_LINE = re.compile(
    r"^(?:lời giải|hướng dẫn giải|giải thích|solution)\s*[:.]?$", re.I
)
CHOSEN_LINE = re.compile(
    r"^(?:chọn|đáp án(?: đúng)?(?: là)?)\s+(?:đáp án\s+)?([A-H])\.?$", re.I
)
PASSAGE_RANGE = re.compile(
    r"(?:(?:câu|questions?)\s+(?:from\s+|hỏi\s+)?|(?:from|từ)\s+)(\d{1,3})\s*"
    r"(?:-|–|đến(?:\s+câu)?|to|tới)\s*(\d{1,3})\b",
    re.I,
)
PASSAGE_LINE = re.compile(
    r"^(?:đọc\s+(?:đoạn|văn bản|ngữ liệu|bài|kĩ|kỹ|các)|read\s+the|dựa vào|sử dụng"
    r"|cho (?:đoạn|thông tin|biết).{0,60}trả lời|mark the letter)",
    re.I,
)
PART_LINE = re.compile(r"^phần\s+([a-z0-9]+)\s*[.)\-–:]\s*(.*)$", re.I)
OPTION_LINE = re.compile(r"^([*#\ue000]?)(?:([A-H])[.)]\s*|([a-zA-Z])[.)]\s+)(\S.*)$")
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
    value = value.replace(MARKED, "")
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


def _split_inline_options(line):
    """Return one line per option for "A. 1   B. 2   C. 3", leaving math alone."""
    masked = re.sub(r"\$[^$\n]*\$", lambda m: "x" * len(m[0]), line)
    found = list(INLINE_OPTION.finditer(masked))
    if len(found) < 2:
        return [line]
    starts_option = found[0].start() == len(line) - len(line.lstrip())
    first = ord(found[0][2]) if starts_option else ord("A")
    cuts = []
    for match in found:
        if ord(match[2]) == first + len(cuts):
            cuts.append(match.start())
    if len(cuts) < 2:
        return [line]
    if not starts_option:
        # Options after the question text must be a run of at least three.
        if len(cuts) < 3 or not re.match(r"^[\s*#]*(?:câu|question)\s+\d", line, re.I):
            return [line]
        cuts.insert(0, 0)
    return [line[a:b].strip() for a, b in zip(cuts, cuts[1:] + [len(line)])]


def _group_answer(items, value):
    """Read "ĐSĐS", "Đ, S, Đ, S" or "a) Đúng; b) Sai" as a grouped key."""
    if "=" in value:
        return value.lower()
    words = re.findall(r"\b(đúng|sai|true|false|đ|s)\b", value, re.I)
    if len(words) != len(items):
        compact = re.sub(r"[\s,;\-–]+", "", value)
        words = list(compact) if re.fullmatch(r"[đsĐS]+", compact) else []
    if len(words) != len(items):
        return None
    return ", ".join(f"{item['id']}={w.lower()}" for item, w in zip(items, words))


def _key_table(lines):
    """Read number/letter pairs from an answer section after the exam."""
    pairs, leftovers, numbers = [], [], None
    item = r"(?<![\w,.])(?:câu\s*)?(\d{1,3})\s*[.:)\-–]?\s*([A-H])(?!\w)"
    for raw in lines:
        line = raw.replace("**", "").strip()
        if not line or re.fullmatch(r"[-:| ]+", line) or KEY_HEADING.match(line):
            continue
        if "|" in line:
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            digits = [re.sub(r"^câu\s*", "", c, flags=re.I).rstrip(".:") for c in cells]
            if (
                any(d.isdigit() for d in digits)
                and not any(re.search(r"\d", d) and not d.isdigit() for d in digits)
                and not any(re.fullmatch(r"[A-H]", d) for d in digits)
            ):
                numbers = digits
                continue
            if numbers and len(numbers) == len(cells):
                pairs += [
                    (n, c.upper())
                    for n, c in zip(numbers, cells)
                    if n.isdigit() and re.fullmatch(r"[A-Ha-h]", c)
                ]
                numbers = None
                continue
            line = " ".join(cells)
        found = re.findall(item, line, re.I)
        rest = re.sub(item, "", line, flags=re.I)
        if found and not rest.strip(" ,;.|"):
            pairs += [(n, letter.upper()) for n, letter in found]
        else:
            leftovers.append(raw.strip())
    return pairs, leftovers


def _attach_key_table(sections, tail):
    pairs, leftovers = _key_table(tail)
    by_id, unmatched, warnings = {}, [], []
    for s in sections:
        for g in s["groups"]:
            for q in g["questions"]:
                by_id.setdefault(q["id"], []).append(q)
    for qid, letter in pairs:
        choices = [q for q in by_id.get(str(int(qid)), []) if q["kind"] == "MC"]
        value = letter.lower()
        if len(choices) != 1 or value not in {o["id"] for o in choices[0]["options"]}:
            unmatched.append(qid + letter)
        elif not choices[0].get("key"):
            choices[0]["key"] = [value]
        elif choices[0]["key"] != [value]:
            choices[0].setdefault("import_issues", []).append(
                f"Đáp án trong câu khác bảng đáp án cuối đề ({letter}). Chọn lại đáp án đúng."
            )
    if unmatched:
        warnings.append(
            "Bảng đáp án cuối đề có mục chưa ghép được: "
            + ", ".join(unmatched[:12])
            + "."
        )
    return warnings, leftovers


def parse_plain(source):
    sections = []
    section = group = question = target = None
    fenced = False
    count = 0
    pending, dropped, tail = [], [], None
    passage_end = None

    def add_part(part_id, title):
        entry = {"id": part_id, "title": title, "groups": []}
        sections.append(entry)
        return entry

    def finish():
        if not question or question.pop("_open", None) is None:
            return
        answer = question.pop("_answer", None)
        marked = question.pop("_marked", [])
        style = question.pop("_style", None)
        kind = question.get("kind")
        items = question.get("options", [])
        title = section["title"].casefold()
        grouped = _group_answer(items, answer) if answer and len(items) == 4 else None
        if not kind:
            kind = "SA"
            if items:
                kind = "MC"
                if (
                    len(items) == 4
                    and not marked
                    and (grouped or (style == "lower" and not answer))
                ):
                    kind = "TG"
                elif len(marked) > 1 or (
                    answer and len(re.split(r"[,;]|\s+và\s+", answer, flags=re.I)) > 1
                ):
                    kind = "MA"
                if kind != "TG":
                    question["_infer_choice"] = True
            elif "tự luận" in title and not answer:
                kind = "ES"
            question["kind"] = kind
        if answer and kind == "TG" and grouped:
            question["key"] = read_key(question, grouped)
        elif answer and kind != "ES":
            question["key"] = read_key(question, _simple_key(question, answer))
        elif marked and kind in {"MC", "MA"}:
            question["key"] = marked

    def lines():
        in_code = False
        for number, raw in enumerate(source.splitlines(), 1):
            if raw.strip().startswith("```"):
                in_code = not in_code
            pieces = [raw] if in_code else _split_inline_options(raw)
            for piece in pieces:
                yield number, piece

    for lineno, line in lines():
        marker = re.sub(r"^#{1,6}\s+", "", unicodedata.normalize("NFC", line.strip()))
        marker = re.sub(r"^\*\*([^*]+?[:.)])\*\*\s*", r"\1 ", marker).strip()
        plain = marker.replace(MARKED, "").strip()
        if not OPTION_LINE.match(marker):
            line, marker = line.replace(MARKED, ""), plain
        if tail is not None:
            tail.append(line.replace(MARKED, ""))
            continue
        if marker.startswith("```"):
            fenced = not fenced
        if fenced or marker.startswith("```"):
            if target:
                record, field = target
                record[field] = record[field] + "\n" + line
            continue
        part = PART_LINE.fullmatch(marker)
        start = (
            QUESTION_LINE.fullmatch(marker)
            or SCORED_LINE.fullmatch(marker)
            or BARE_LINE.fullmatch(marker)
        )
        complete = question and (question.get("options") or question.get("_answer"))
        passage = not start and (
            (
                PASSAGE_RANGE.search(plain)
                and (
                    PASSAGE_LINE.match(plain)
                    or re.match(r"^(?:từ|from|questions?)\b", plain, re.I)
                )
            )
            or (PASSAGE_LINE.match(plain) and (complete or not question))
        )
        if passage and target and target[1] in {"prompt", "explanation"}:
            passage = bool(PASSAGE_RANGE.search(plain)) and target[1] != "prompt"
        beginning = re.match(r"^ngữ liệu\s*:\s*(.*)$", marker, re.I)
        try:
            if part:
                finish()
                if any(s["id"].casefold() == part[1].casefold() for s in sections):
                    raise PaperError(f"Mã phần {part[1]} bị trùng.")
                section = add_part(part[1], part[2] or f"Phần {part[1]}")
                dropped += pending
                pending.clear()
                passage_end = group = question = target = None
            elif question and (
                END_LINE.fullmatch(plain)
                or (
                    KEY_HEADING.fullmatch(plain)
                    and (plain.casefold().startswith("bảng") or plain.isupper())
                )
            ):
                finish()
                group = question = target = None
                tail = []
            elif passage:
                finish()
                section = section or add_part("I", "Phần 1")
                dropped += pending
                pending.clear()
                covered = PASSAGE_RANGE.search(plain)
                passage_end = int(covered[2]) if covered else None
                group = {
                    "id": f"g{len(section['groups']) + 1}",
                    "prompt": line.strip(),
                    "questions": [],
                }
                section["groups"].append(group)
                question = None
                target = (group, "prompt")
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
                if passage_end is not None and int(qid) > passage_end:
                    passage_end = group = None
                note, body = (start[2] or "").strip(), start[3]
                score = SCORE_LABEL.fullmatch(note)
                early = LEADING_SCORE.match(body)
                if early:
                    body = body[early.end() :]
                value = score or early
                dropped += pending
                pending.clear()
                if any(
                    q["id"] == qid for g in section["groups"] for q in g["questions"]
                ):
                    raise PaperError(f"Câu {qid} bị trùng trong phần {section['id']}.")
                question = {
                    "id": qid,
                    "body": body,
                    "points": value[1].replace(",", ".") if value else "1",
                    "_plain": True,
                    "_open": True,
                }
                if note and not score:
                    question["tags"] = note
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
            elif question and SOLUTION_LINE.fullmatch(plain):
                question.setdefault("explanation", "")
                target = (question, "explanation")
            elif (
                question
                and question.get("options")
                and (chosen := CHOSEN_LINE.fullmatch(plain))
            ):
                question.setdefault("_answer", chosen[1])
            elif question and (field := FIELD_LINE.fullmatch(plain)):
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
                if TARGET_LINE.fullmatch(marker):
                    key = "targets"
                    entry = {"id": option[1].lower(), "text": option[2]}
                else:
                    key = "options"
                    letter = option[2] or option[3]
                    if re.match(r"[a-d]\)", plain):
                        question["_style"] = "lower"
                    entry = {
                        "id": letter.lower(),
                        "text": option[4].replace(MARKED, ""),
                    }
                    if option[1]:
                        question.setdefault("_marked", []).append(entry["id"])
                question.setdefault(key, []).append(entry)
                target = (entry, "text")
            elif target:
                record, field = target
                record[field] = record[field] + "\n" + line
            elif plain:
                pending.append(line)
        except PaperError as err:
            raise PaperError(f"Dòng {lineno}: {err}") from err
    finish()
    if fenced:
        raise PaperError("Khối Markdown ba dấu backtick chưa đóng.")
    if not sections or not any(g["questions"] for s in sections for g in s["groups"]):
        raise PaperError(
            "Không tìm thấy đề theo mẫu. Bắt đầu bằng “Câu 1. Nội dung” hoặc dùng mẫu nâng cao."
        )
    dropped += pending
    warnings = []
    if tail:
        warnings, leftovers = _attach_key_table(sections, tail)
        dropped += leftovers
    dropped = [re.sub(r"\s+", " ", item).strip() for item in dropped if item.strip()]
    if dropped:
        warnings.append(
            f"{len(dropped)} dòng ngoài câu hỏi chưa đưa vào đề: "
            + " · ".join(f"“{item[:70]}”" for item in dropped[:4])
            + ("…" if len(dropped) > 4 else "")
        )
    result = {"sections": sections, "scale10": False}
    if warnings:
        result["_warnings"] = warnings
    return result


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
    source = source.replace(MARKED, "")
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


def _math_char(node, name, default):
    found = node.find(f"{M}{name}Pr/{M}chr")
    return default if found is None else found.get(M + "val", default)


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
    if tag == "d":
        pr = node.find(M + "dPr")

        def fence(name, default):
            found = pr.find(M + name) if pr is not None else None
            value = default if found is None else found.get(M + "val", "")
            return {"{": r"\{", "}": r"\}", "": "."}.get(value, value)

        inner = ",".join(_math(n) for n in node.findall(M + "e"))
        left, right = fence("begChr", "("), fence("endChr", ")")
        return rf"\left{left} {inner} \right{right}"
    if tag == "nary":
        symbol = {
            "∑": r"\sum",
            "∏": r"\prod",
            "∫": r"\int",
            "∬": r"\iint",
        }.get(_math_char(node, "nary", "∫"))
        if not symbol:
            raise PaperError("Công thức Word dùng cấu trúc chưa hỗ trợ.")
        low, high = child("sub"), child("sup")
        return (
            symbol
            + ("_{" + low + "}" if low else "")
            + ("^{" + high + "}" if high else "")
            + " "
            + child("e")
        )
    if tag == "func":
        return (
            re.sub(r"^(sin|cos|tan|cot|log|ln|lim|max|min)\b", r"\\\1", child("fName"))
            + " "
            + child("e")
        )
    if tag in {"fName", "lim"}:
        return "".join(_math(n) for n in node)
    if tag == "limLow":
        base = re.sub(r"^(lim|max|min)$", r"\\\1", child("e"))
        return base + "_{" + child("lim") + "}"
    if tag == "acc":
        accent = {
            "\u20d7": r"\vec",
            "\u0305": r"\overline",
            "\u0302": r"\widehat",
            "\u0303": r"\tilde",
        }.get(_math_char(node, "acc", "\u0302"))
        if not accent:
            raise PaperError("Công thức Word dùng cấu trúc chưa hỗ trợ.")
        return accent + "{" + child("e") + "}"
    if tag == "bar":
        return r"\overline{" + child("e") + "}"
    if tag == "eqArr":
        rows = r" \\ ".join(_math(n).replace("&", "") for n in node.findall(M + "e"))
        return r"\begin{array}{l}" + rows + r"\end{array}"
    if tag == "m":
        rows = r" \\ ".join(
            " & ".join(_math(n) for n in row.findall(M + "e"))
            for row in node.findall(M + "mr")
        )
        return r"\begin{matrix}" + rows + r"\end{matrix}"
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


def _numbering(archive, names):
    """Return a function that spells out Word automatic numbering."""
    if "word/numbering.xml" not in names:
        return lambda node: ""
    root = _xml(archive, "word/numbering.xml")
    abstract, numbers, counters = {}, {}, {}

    def setting(level, name, default):
        found = level.find(W + name)
        return default if found is None else found.get(W + "val", default)

    for item in root.findall(W + "abstractNum"):
        abstract[item.get(W + "abstractNumId")] = {
            int(level.get(W + "ilvl", "0")): (
                setting(level, "numFmt", "decimal"),
                setting(level, "lvlText", ""),
                int(setting(level, "start", "1")),
            )
            for level in item.findall(W + "lvl")
        }
    for item in root.findall(W + "num"):
        ref = item.find(W + "abstractNumId")
        if ref is not None:
            numbers[item.get(W + "numId")] = abstract.get(ref.get(W + "val"), {})

    def label(node):
        props = node.find(f"{W}pPr/{W}numPr")
        if props is None:
            return ""
        num, level = props.find(W + "numId"), props.find(W + "ilvl")
        num_id = num.get(W + "val") if num is not None else ""
        depth = int(level.get(W + "val", "0")) if level is not None else 0
        levels = numbers.get(num_id, {})
        if depth not in levels or levels[depth][0] in {"bullet", "none"}:
            return ""
        state = counters.setdefault(num_id, {})
        state[depth] = state.get(depth, levels[depth][2] - 1) + 1
        for deeper in [d for d in state if d > depth]:
            del state[deeper]

        def spell(match):
            at = int(match[1]) - 1
            if at not in levels:
                return ""
            style, _, start = levels[at]
            current = state.get(at, start)
            if style in {"upperLetter", "lowerLetter"} and 1 <= current <= 26:
                letter = chr(ord("a") + current - 1)
                return letter.upper() if style == "upperLetter" else letter
            return str(current)

        return re.sub(r"%([1-9])", spell, levels[depth][1]).strip() + " "

    return label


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

            number = _numbering(archive, names)

            def run(node):
                value = "".join(walk(child) for child in node)
                props = node.find(W + "rPr")
                if props is None or not value.strip() or "![" in value:
                    return value
                align = props.find(W + "vertAlign")
                place = align.get(W + "val") if align is not None else ""
                if place in {"superscript", "subscript"}:
                    raw = value.strip().replace("−", "-").replace("$", "")
                    if not re.fullmatch(r"[A-Za-z0-9+\-=()]+", raw):
                        raw = chr(92) + "text{" + raw + "}"
                    return (
                        "$"
                        + ("^" if place == "superscript" else "_")
                        + "{"
                        + raw
                        + "}$"
                    )
                line = props.find(W + "u")
                if (
                    line is not None
                    and line.get(W + "val") not in {None, "none"}
                    and re.match(r"\s*[A-H](?:\s*$|\s*[.)])", value)
                ):
                    lead = len(value) - len(value.lstrip())
                    return value[:lead] + MARKED + value[lead:]
                return value

            def walk(node):
                if node.tag == W + "r":
                    return run(node)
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
                    lines.append(number(item) + walk(item))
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
