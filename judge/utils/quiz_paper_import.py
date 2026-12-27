"""Deterministic Quiz import for Markdown and Word documents."""

import io
import posixpath
import re
import unicodedata
import zlib
from copy import deepcopy
from zipfile import BadZipFile, ZipFile
from xml.etree import ElementTree as ET

from judge.utils.quiz_paper import MAX_QUESTIONS, PaperError, PictureError, number

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
MAX_FILE = 10 * 1024 * 1024
MAX_PROJECT = 30 * 1024 * 1024
QUESTION_LINE = re.compile(
    r"^#?(?:câu|question)\s+([0-9]{1,5})\s*(?:[(\[]([^()\[\]]{1,40})[)\]]\s*)?[.)\-–:]\s*(.*)$",
    re.I,
)
# "Câu 1 (0,25 điểm) nội dung" has no separator after the score.
# The text editor also shows drafts whose ids are not plain numbers.
CODE_LINE = re.compile(
    r"^(?:câu)\s+((?=[A-Za-z0-9_-]*[0-9])[A-Za-z0-9_-]{1,64})\s*(?:[(\[]([^()\[\]]{1,40})[)\]]\s*)?[.:]\s*(.*)$",
    re.I,
)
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
    r"|cho (?:đoạn|thông tin|biết).{0,60}trả lời|mark the letter|listen\s+to|you will hear|nghe\s+(?:đoạn|bài)"
    r"|choose the)",
    re.I,
)
PART_LINE = re.compile(r"^phần\s+([a-z0-9_-]+)\s*[.)\-–:]\s*(.*)$", re.I)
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


EACH_POINTS = re.compile(r"^điểm mỗi câu\s*:\s*([0-9]+(?:[.,][0-9]+)?)$", re.I)
EACH_SENTENCE = re.compile(
    r"mỗi câu (?:trả lời )?đúng được ([0-9]+(?:[.,][0-9]+)?) điểm", re.I
)
PICTURE_LINE = re.compile(r"^phương án trong hình\s*:\s*A\s*[-–]\s*([B-H])$", re.I)
SOLUTIONS_HEADING = re.compile(
    r"^(?:lời giải|hướng dẫn giải|đáp án và lời giải|đáp án chi tiết)(?:\s+(?:chi tiết|tham khảo))?\s*:?$",
    re.I,
)
SOLVED_LINE = re.compile(r"^(?:câu|question)\s+(\d{1,5})\s*[.:)]\s*(.*)$", re.I)
SMART_TAG = re.compile(r"</?#?(?:g[0-4r]?|pr|mpr|dvt|ud|qg)>", re.I)
META_FIELDS = {
    "tên đề": "title",
    "môn": "subject",
    "kiến thức": "topic",
    "chủ đề": "topic",
    "thời gian": "minutes",
    "điểm mỗi câu": "points",
}
META_LINE = re.compile(
    r"^\|?\s*(tên đề|môn|kiến thức|chủ đề|thời gian|điểm mỗi câu)\s*[:|]\s*(.+?)\s*\|?$",
    re.I,
)
PAIR_LINE = re.compile(r"^(.+?\S)\s+=\s+(\S.*)$")
STEP_LINE = re.compile(r"^(\d{1,2})[.)]\s+(\S.*)$")
INLINE_FILL = re.compile(r"\[\[([^\[\]]+)\]\]")
TAGS = re.compile(r"</?[ui]>|\*\*")


def is_marker(line, prompt=False):
    """True when a line of ordinary content would be read as structure."""
    plain = re.sub(r"^#{1,6}\s+", "", line.strip())
    patterns = (
        PART_LINE,
        QUESTION_LINE,
        CODE_LINE,
        SCORED_LINE,
        BARE_LINE,
        OPTION_LINE,
        TARGET_LINE,
        FIELD_LINE,
        END_LINE,
        SOLUTION_LINE,
        CHOSEN_LINE,
        KEY_HEADING,
        SOLUTIONS_HEADING,
        EACH_POINTS,
        PICTURE_LINE,
    )
    return bool(
        any(p.fullmatch(plain) for p in patterns)
        or re.match(r"^(?:ngữ liệu\s*:|hết ngữ liệu|hướng dẫn\s*:)", plain, re.I)
        or (not prompt and PASSAGE_LINE.match(plain))
    )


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
            for group in re.split(r"\s*;\s*" if kind == "FB" else r"\s+;\s+", raw)
        ]
    return raw


KEY_PART = re.compile(r"^phần\s+([ivx]{1,5}|\d{1,2}|[a-z])(?!\w)[^|]*$", re.I)
ROMAN = {
    name: at
    for at, name in enumerate(
        "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(),
        1,
    )
}


def _is_exam_key(lines):
    """An answer sheet as schools issue it, not a list of "code | answer"."""
    for raw in lines:
        line = raw.replace("**", "").strip().lstrip("#").strip()
        if re.fullmatch(r"[^|/]+/[^|/]+\|[^|]+", line.strip("|")):
            continue  # "part/question | answer", whatever the answer holds
        if KEY_PART.match(line) or line.strip("|").count("|") >= 3:
            return True
        if len(re.findall(r"(?<![\w,./])\d{1,3}\s*[.:)\-–]?\s*[A-H](?!\w)", line)) > 1:
            return True
    return False


def _apply_exam_key(data, lines):
    """Read an answer sheet by part: letters, true/false groups, short answers."""
    sections = deepcopy(data["sections"])
    # A paper typed in the editor has its own codes: count its parts and
    # questions the way they are printed.
    names, numbers = {}, {}
    for at, section in enumerate(sections, 1):
        title = KEY_PART.match(TAGS.sub("", section.get("title", "")).strip())
        for name in (section["id"], title and title[1]):
            if name:
                names.setdefault(name.casefold(), section["id"])
        numbers[at] = section["id"]
    tail = []
    for raw in lines:
        line = TAGS.sub("", raw).replace("**", "").strip().lstrip("#").strip()
        part = KEY_PART.match(line)
        if part:
            name = part[1].casefold()
            if name.isdigit():
                order = int(name)
            elif name in ROMAN:
                order = ROMAN[name]
            else:  # "Phần C"; a numeral written wrong has no place of its own
                order = ord(name) - 96 if len(name) == 1 else None
            target = names.get(name) or numbers.get(order)
            if target is None:
                raise PaperError(
                    f"Tệp đáp án có “{line[:60]}” nhưng đề không có phần này."
                )
            tail.append(f"Phần {target}")
        else:
            tail.append(raw)
    for section in sections:
        items = [q for g in section["groups"] for q in g["questions"]]
        if all(
            not q["id"].isdigit() or int(q["id"]) == n for n, q in enumerate(items, 1)
        ):
            for at, q in enumerate(items, 1):
                q["_id"], q["id"] = q["id"], str(at)
    given = []
    warnings, leftovers = _attach_tail(sections, tail, given)
    missed = [
        line
        for line in leftovers
        if re.match(r"\W*(?:câu\s*)?\d{1,3}\s*[.:)|]", line, re.I)
    ]
    if missed:
        warnings.append("Chưa đọc được: " + "; ".join(x[:60] for x in missed[:5]) + ".")
    if warnings:
        raise PaperError("Tệp đáp án: " + " ".join(warnings))
    if not given:
        raise PaperError(
            "Tệp đáp án chưa có câu nào khớp với đề. Kiểm tra số câu và tên phần."
        )
    for section in sections:
        for group in section["groups"]:
            for q in group["questions"]:
                if "_id" in q:
                    q["id"] = q.pop("_id")
    data["sections"] = sections
    answered = {id(question) for question, _ in given}
    return {
        (s["id"], q["id"])
        for s in sections
        for g in s["groups"]
        for q in g["questions"]
        if id(q) in answered
    }


def apply_key(data, value):
    """Set the keys an answer file gives; returns the (part, question) it covers."""
    value = value.replace(MARKED, "")
    if _is_exam_key(value.splitlines()):
        return _apply_exam_key(data, value.splitlines())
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
        set_answer_key(index[pair], answer.strip(), normalize_letters=True)
    if not seen:
        raise PaperError("Bảng đáp án chưa có hàng nào. Dùng mã-phần/mã-câu | đáp án.")
    return seen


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


def key_label(question, key=None):
    """The key as a teacher reads it: letters on paper, or the texts themselves."""
    key = question.get("key") if key is None else key
    kind = question.get("kind")
    texts = {
        item.get("id"): " ".join(str(item.get("text", "")).split())
        for item in question.get("options") or []
    }
    if kind == "TG" and isinstance(key, dict):
        return ", ".join(f"{i}) {'Đúng' if v else 'Sai'}" for i, v in key.items())
    if kind == "MT" and isinstance(key, dict):
        targets = {
            item.get("id"): " ".join(str(item.get("text", "")).split())
            for item in question.get("targets") or []
        }
        return "; ".join(
            f"{texts.get(i) or i} → {targets.get(v) or v}" for i, v in key.items()
        )
    if kind == "NU" and key is not None:
        return str(key).replace(".", ",")
    if kind == "OR" and isinstance(key, list):
        return " → ".join(texts.get(item) or str(item) for item in key)
    if kind in {"MC", "MA"} and isinstance(key, list):
        ids = [option.get("id") for option in question.get("options") or []]
        return ", ".join(
            chr(65 + ids.index(item)) if item in ids else str(item) for item in key
        )
    return format_key({**question, "key": key})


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
        label = re.match(r"^[\s*#]*(?:câu|question)\s+\d+\s*[.:)]?", line, re.I)
        empty = label and not line[label.end() : cuts[0]].strip()
        if not label or (len(cuts) < 3 and not empty):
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


def _no_answer(cell):
    return not cell.strip(" -–—.…")


def _is_points_row(cells):
    return re.match(r"(?:thang\s+|số\s+)?điểm\b", cells[0], re.I)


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
                if _is_points_row(cells):
                    continue
                for n, c in zip(numbers, cells):
                    if not n.isdigit() or _no_answer(c):
                        continue
                    if re.fullmatch(r"[A-Ha-h]", c):
                        pairs.append((n, c.upper()))
                    else:
                        # "A, C" or a slip: never dropped without a word.
                        leftovers.append(f"Câu {n}: {c}")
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


def _tail_answer(question, value):
    """The key of a grouped, short or numeric question as an answer table has it."""
    value = value.replace("**", "").strip().rstrip(";")
    if not value:
        return None
    if question["kind"] == "TG":
        items = question["options"]
        labels = re.findall(r"(?<!\w)([a-d])\s*[).:\-–=]", value, re.I)
        # The sheet labels statements by their place on paper, not by their code.
        if labels and "".join(labels).lower() != "abcd"[: len(items)]:
            return None
        if "=" in value:
            value = re.sub(r"[a-d]\s*=", " ", value, flags=re.I)
        value = _group_answer(items, value)
        return read_key(question, value) if value else None
    if question["kind"] == "TF":
        key = read_key(question, value.rstrip("."))
        return key if key in (["true"], ["false"]) else None
    # "- 3" may be a dash or a sign, and "-3 2. 0,3" holds two answers.
    if (
        len(value) > 60
        or re.match(r"[-–]\s", value)
        or re.search(r"\s\d{1,3}[.:)]\s", value)
    ):
        return None
    if question["kind"] == "NU":
        try:
            number(value)
        except PaperError:
            return None
    return read_key(question, value)


def _typed_keys(lines, find):
    """Take true/false groups and short answers out of an answer section.

    Returns (question, key) pairs and the lines left for the letter table."""
    found, rest, numbers, grid = [], [], None, {}

    def take(qid, value):
        question = find(qid)
        key = _tail_answer(question, value) if question else None
        if key is not None:
            found.append((question, key))
        return key is not None

    for raw in lines:
        line = raw.replace("**", "").strip()
        if "|" not in line:
            numbers = None
            pieces = re.split(
                r"(?<=\S)[\s;,]+(?=câu\s*\d{1,3}\s*[.:)])", line, flags=re.I
            )
            for piece in pieces:
                row = re.fullmatch(
                    r"(?:câu\s*(\d{1,3})\s*[.:)]?|(\d{1,3})\s*[.:)])\s+(\S.*)",
                    piece,
                    re.I,
                )
                if not row or not take(row[1] or row[2], row[3]):
                    rest.append(raw if len(pieces) == 1 else piece)
            continue
        if re.fullmatch(r"[-:| ]+", line):
            rest.append(raw)
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        plain = [re.sub(r"^câu\s*", "", c, flags=re.I).rstrip(".:") for c in cells]
        if (
            len(cells) > 1
            and not cells[0].isdigit()
            and not re.fullmatch(r"câu\s*\d+\.?", cells[0], re.I)
            and all(n.isdigit() for n in plain[1:])
            and (numbers is None or re.match(r"câu|question", cells[0], re.I))
        ):
            # Letters belong to the other reader, which needs this row too.
            numbers = plain[1:] if any(find(n) for n in plain[1:]) else None
            if numbers is None:
                rest.append(raw)
            continue
        if numbers and len(cells) == len(numbers) + 1:
            if _is_points_row(cells):
                continue
            part = re.fullmatch(r"(?:ý\s*)?([a-d])[).]?", cells[0], re.I)
            for qid, value in zip(numbers, cells[1:]):
                if not part:
                    if not _no_answer(value) and not take(qid, value):
                        # Letters of a mixed table, or a slip to report.
                        rest.append(f"Câu {qid}: {value}")
                    continue
                answers = grid.setdefault(qid, {})
                answers[part[1].lower()] = value
                if len(answers) == 4 and take(
                    qid, " ".join(answers[x] for x in "abcd")
                ):
                    del grid[qid]
            continue
        if (
            len(cells) > 1
            and plain[0].isdigit()
            and (len(cells) == 2 or find(plain[0]) and find(plain[0])["kind"] == "TG")
            and take(plain[0], " ".join(cells[1:]))
        ):
            continue
        rest.append(raw)
    rest += [
        f"Câu {qid}: " + ", ".join(f"{k}) {v}" for k, v in answers.items())
        for qid, answers in grid.items()
        if not all(_no_answer(v) for v in answers.values())
    ]
    return found, rest


def _attach_tail(sections, tail, given=None):
    """Join the answer table and the worked solutions that follow the exam.

    With a list in "given" the tail is a separate answer sheet: it replaces the
    keys of the exam and each question may be answered once."""
    chunks, solved, current, part = [(None, [])], [], None, None
    solving = False
    for raw in tail:
        line = TAGS.sub("", raw).strip()
        heading = PART_LINE.fullmatch(line) or re.fullmatch(
            r"phần\s+([a-z0-9_-]+)(?:\s*\([^()]*\))?", line, re.I
        )
        if heading:
            part = heading[1].casefold()
            chunks.append((part, []))
            current = None
            continue
        if SOLUTIONS_HEADING.fullmatch(line) and not line.casefold().startswith(
            "đáp án"
        ):
            solving = True
            continue
        start = SOLVED_LINE.fullmatch(line)
        rest = start[2] if start else ""
        letter = re.match(
            r"(?:chọn|đáp án(?: đúng)?(?: là)?)\s*:?\s*(?:đáp án\s+)?([A-H])\b",
            rest,
            re.I,
        )
        if start and (solving or letter):
            current = [part, start[1], letter[1].lower() if letter else None, [rest]]
            solved.append(current)
        elif current is not None:
            current[3].append(raw)
        else:
            chunks[-1][1].append(raw)
    by_id, unmatched, warnings, leftovers = {}, [], [], []
    for s in sections:
        for g in s["groups"]:
            for q in g["questions"]:
                by_id.setdefault(q["id"], []).append((s["id"].casefold(), q))

    def find(where, qid, kinds=None):
        found = [
            q
            for sid, q in by_id.get(str(int(qid)), [])
            if (where is None or sid == where) and (kinds is None or q["kind"] in kinds)
        ]
        return found[0] if len(found) == 1 else None

    def settle(question, value, origin):
        # A letter names one choice; the key of a numeric question stays a text.
        letter = isinstance(value, str) and question["kind"] in {"MC", "MA"}
        key = [value] if letter else value
        if given is not None:
            for other, before in given:
                if other is question and before != key:
                    raise PaperError(
                        f"Tệp đáp án ghi câu {question['id']} hai lần khác nhau."
                    )
            given.append((question, key))
            question["key"] = key
            return
        if not question.get("key"):
            question["key"] = key
        elif question["key"] != key:
            shown = key_label(question, key)
            issue = f"Đáp án trong câu khác {origin} ({shown}). Chọn lại đáp án đúng."
            if issue not in question.setdefault("import_issues", []):
                question["import_issues"].append(issue)

    def several(where, line):
        """ "5. A, C" on an answer sheet: a question with several right choices."""
        row = re.fullmatch(
            r"\W*(?:câu\s*)?(\d{1,3})\s*[.:)|]?\s*([A-H](?:[\s,;]+(?:và\s+)?[A-H])+)\W*",
            line.replace("**", ""),
            re.I,
        )
        question = row and find(where, row[1], {"MA"})
        if not question:
            return False
        ids = [o["id"] for o in question["options"]]
        chosen = [ord(x) - 65 for x in re.findall(r"\b[A-H]\b", row[2].upper())]
        if max(chosen) >= len(ids):
            return False
        settle(question, [ids[at] for at in sorted(set(chosen))], "bảng đáp án cuối đề")
        return True

    for where, rows in chunks:
        typed, rows = _typed_keys(
            rows, lambda qid: find(where, qid, {"TG", "SA", "NU", "TF"})
        )
        for question, key in typed:
            settle(question, key, "bảng đáp án cuối đề")
        pairs, rest = _key_table(rows)
        leftovers += [line for line in rest if not several(where, line)]
        for qid, letter in pairs:
            question = find(where, qid, {"MC"} if given is None else {"MC", "MA"})
            value = letter.lower()
            if question and given is not None:
                # The sheet names a choice by its letter on paper.
                ids = [o["id"] for o in question["options"]]
                at = ord(value) - 97
                value = ids[at] if at < len(ids) else None
            if not question or value not in {o["id"] for o in question["options"]}:
                unmatched.append(qid + letter)
            else:
                settle(question, value, "bảng đáp án cuối đề")
    lost = []
    for where, qid, letter, body in solved:
        question = find(where, qid)
        if question is None:
            lost.append(qid)
            continue
        text_body = "\n".join(body).strip()
        if text_body and not question.get("explanation", "").strip():
            question["explanation"] = text_body
        if letter and question["kind"] == "MC":
            if letter in {o["id"] for o in question["options"]}:
                settle(question, letter, "lời giải cuối đề")
    if unmatched:
        warnings.append(
            "Bảng đáp án cuối đề có mục chưa ghép được: "
            + ", ".join(unmatched[:12])
            + "."
        )
    if lost:
        warnings.append(
            "Lời giải cuối đề chưa ghép được với câu: " + ", ".join(lost[:12]) + "."
        )
    return warnings, leftovers


KEY_PAIRS = r"(?:(?:câu\s*)?\d{1,3}\s*[.:)\-–]?\s*[A-H](?!\w)[ \t,;.|]*){2,}\**[ \t]*$"
KEY_INLINE = re.compile(
    r"^[ \t#*]*(?:bảng\s+đáp\s*án|answer\s+key|hướng\s+dẫn\s+chấm)[^:\n|\d]{0,30}:?"
    rf"\**\s*(?={KEY_PAIRS})",
    re.I | re.M,
)
# "Đáp án: 1B 2A" may also belong to the last question, so it counts as the list
# of the whole exam only with capital letters and one pair for every question.
KEY_BARE = re.compile(
    r"^[ \t#*]*[Đđ](?:áp\s*án|ÁP\s*ÁN)[ \t]*:?\**[ \t]*"
    r"(?P<pairs>(?:(?:[Cc]âu\s*)?\d{1,3}\s*[.:)\-–]?\s*[A-H](?!\w)[ \t,;.|]*){2,})"
    r"\**\s*\Z",
    re.M,
)


def open_key_list(source):
    """Put an answer list that shares a line with its heading on its own line.

    Left alone it would become part of the last choice, in front of students.
    """
    source = KEY_INLINE.sub("BẢNG ĐÁP ÁN\n", source)
    bare = KEY_BARE.search(source)
    if bare:
        asked = [
            str(int(found[1]))
            for found in map(
                lambda line: QUESTION_LINE.match(line.strip()), source.splitlines()
            )
            if found
        ]
        listed = [str(int(n)) for n in re.findall(r"\d{1,3}", bare["pairs"])]
        if listed == asked:
            source = source[: bare.start()] + "BẢNG ĐÁP ÁN\n" + bare["pairs"].strip()
    return source


def parse_plain(source, editing=False):
    if not editing:
        source = open_key_list(source)
    sections = []
    section = group = question = target = None
    fenced = False
    count = 0
    pending, dropped, tail = [], [], None
    passage_end = None
    meta = {}
    each_by_part = {}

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
        picture = question.pop("_picture", None)
        kind = question.get("kind")
        items = question.get("options", [])
        title = section["title"].casefold()
        if (
            not kind
            and "tự luận" in title
            and not any(label in title for label in ("trắc nghiệm", "trả lời ngắn"))
        ):
            kind = question["kind"] = "ES"
        if kind in {"ES", "SA", "NU", "FB"} and items:
            # Subtasks a), b) are part of an open question, not answer choices.
            question["body"] = "\n".join(
                [question["body"]]
                + [o.get("_lead", o["id"] + ". ") + o["text"] for o in items]
            )
            question.pop("options", None)
            items = []
        # Sentences a. b. c. above the choices A. B. C. belong to the question.
        upper = [o for o in items if o.get("_upper")]
        if upper and len(upper) < len(items):
            kept = [o for o in items if not o.get("_upper")]
            question["body"] = "\n".join(
                [question["body"]] + [o["_lead"] + o["text"] for o in kept]
            )
            items = question["options"] = upper
        for option in items:
            option.pop("_upper", None)
            option.pop("_lead", None)
        marked = [m for m in marked if any(o["id"] == m for o in items)]
        for record, fields in [(question, ("body", "explanation"))] + [
            (o, ("text",)) for o in items + question.get("targets", [])
        ]:
            for field in fields:
                if field in record:
                    record[field] = record[field].strip()
        body_lines = question["body"].split("\n")
        if kind == "MT" and not items:
            pairs = [PAIR_LINE.fullmatch(line.strip()) for line in body_lines]
            if any(pairs):
                question["body"] = "\n".join(
                    line for line, pair in zip(body_lines, pairs) if not pair
                ).strip()
                right = list(dict.fromkeys(p[2] for p in pairs if p))
                question["targets"] = [
                    {"id": chr(97 + i), "text": value} for i, value in enumerate(right)
                ]
                left = [p for p in pairs if p]
                question["options"] = [
                    {"id": chr(97 + i), "text": p[1]} for i, p in enumerate(left)
                ]
                question["key"] = {
                    chr(97 + i): chr(97 + right.index(p[2])) for i, p in enumerate(left)
                }
                return
        if kind == "OR" and not items:
            steps = [STEP_LINE.fullmatch(line.strip()) for line in body_lines]
            if any(steps):
                question["body"] = "\n".join(
                    line for line, step in zip(body_lines, steps) if not step
                ).strip()
                question["options"] = [
                    {"id": chr(97 + i), "text": step[2]}
                    for i, step in enumerate(step for step in steps if step)
                ]
                ids = [o["id"] for o in question["options"]]
                order = [v for v in re.findall(r"\d+", answer or "")]
                if order and sorted(order) == sorted(
                    str(i + 1) for i in range(len(ids))
                ):
                    ids = [ids[int(v) - 1] for v in order]
                question["key"] = ids
                return
        if picture and not items:
            letters = "abcdefgh"[: "ABCDEFGH".index(picture) + 1]
            items = question["options"] = [
                {"id": c, "text": c.upper()} for c in letters
            ]
            question["fixed"] = True
            question["kind"] = kind = kind or "MC"
        fills = INLINE_FILL.findall(question["body"])
        if fills and not items and kind in {None, "FB"}:
            numbered = fills == [str(i + 1) for i in range(len(fills))]
            question["kind"] = kind = "FB"
            if not numbered:
                counter = iter(range(1, len(fills) + 1))
                question["body"] = INLINE_FILL.sub(
                    lambda m: f"[[{next(counter)}]]", question["body"]
                )
                question["key"] = [
                    [v.strip() for v in value.split(" / ") if v.strip()]
                    for value in fills
                ]
                return
        grouped = _group_answer(items, answer) if answer and len(items) == 4 else None
        if not kind:
            kind = "SA"
            if items:
                kind = "MC"
                if len(items) == 4 and (
                    (grouped and not (marked and style != "lower"))
                    or (style == "lower" and not answer)
                ):
                    kind = "TG"
                elif len(marked) > 1 or (
                    answer and len(re.split(r"[,;]|\s+và\s+", answer, flags=re.I)) > 1
                ):
                    kind = "MA"
                if kind != "TG":
                    question["_infer_choice"] = True
            elif answer and "±" in answer:
                kind = "NU"
            elif answer and answer.strip().casefold() in {"đúng", "sai"}:
                kind = "TF"
            elif (
                "tự luận" in title
                and not any(label in title for label in ("trắc nghiệm", "trả lời ngắn"))
                and not answer
            ):
                kind = "ES"
            question["kind"] = kind
        if answer and kind == "NU" and "±" in answer:
            answer, tolerance = (v.strip() for v in answer.split("±", 1))
            question["tolerance"] = tolerance
        if answer and kind == "TG" and grouped:
            question["key"] = read_key(question, grouped)
        elif answer and kind != "ES":
            question["key"] = read_key(question, _simple_key(question, answer))
        elif marked and kind == "TG":
            question["key"] = {o["id"]: o["id"] in marked for o in items}
        elif marked and kind in {"MC", "MA"}:
            question["key"] = marked
        if answer and marked:
            expected = (
                {o["id"]: o["id"] in marked for o in items} if kind == "TG" else marked
            )
            found = question.get("key")
            if (sorted(found) if isinstance(found, list) else found) != (
                sorted(expected) if isinstance(expected, list) else expected
            ):
                question.setdefault("import_issues", []).append(
                    "Dòng Đáp án khác phương án được đánh dấu. Chọn lại đáp án đúng."
                )

    def lines():
        in_code = False
        for number, raw in enumerate(source.splitlines(), 1):
            if raw.strip().startswith("```"):
                in_code = not in_code
            pieces = [raw] if in_code else _split_inline_options(raw)
            for piece in pieces:
                yield number, piece

    stream = list(lines())
    upcoming = [
        next(
            (
                re.sub(r"^#{1,6}\s+", "", TAGS.sub("", later).strip())
                for _, later in stream[i + 1 : i + 6]
                if later.strip()
            ),
            "",
        )
        for i in range(len(stream))
    ]
    front = None
    for position, (lineno, line) in enumerate(stream):
        line = SMART_TAG.sub("", line)
        if (
            not editing
            and not sections
            and line.strip() == "---"
            and front is not False
        ):
            front = False if front else True
            continue
        literal = line.lstrip().startswith(chr(92)) and is_marker(line.lstrip()[1:])
        if literal and tail is None:
            line = line.lstrip()[1:]
            if target:
                record, field = target
                record[field] = record[field] + "\n" + line
                continue
        marker = re.sub(r"^#{1,6}\s+", "", unicodedata.normalize("NFC", line.strip()))
        marker = re.sub(r"^\*\*([^*]+?[:.)])\*\*\s*", r"\1 ", marker).strip()
        marker = re.sub(
            r"^(?:\*\*)?(#?(?:câu|question|phần)\s+[^*<]{1,60}?[.:)])(?:\*\*)\s*",
            r"\1 ",
            marker,
            flags=re.I,
        ).strip()
        plain = TAGS.sub("", marker.replace(MARKED, "")).strip()
        if not OPTION_LINE.match(marker):
            line = line.replace(MARKED, "")
            marker = marker.replace(MARKED, "").strip()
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
        if not editing and not sections and (info := META_LINE.fullmatch(plain)):
            meta[META_FIELDS[info[1].casefold()]] = info[2]
            continue
        if not editing and not sections and re.fullmatch(r"\|[-:| ]+\|", plain):
            continue
        share = EACH_POINTS.fullmatch(plain) or (
            EACH_SENTENCE.search(plain) if not question else None
        )
        if share and not question and not (group and group.get("prompt")):
            each_by_part[section["id"] if section else None] = share[1].replace(
                ",", "."
            )
            if EACH_POINTS.fullmatch(plain):
                continue
        part = PART_LINE.fullmatch(plain)
        start = (
            QUESTION_LINE.fullmatch(marker)
            or (CODE_LINE.fullmatch(marker) if editing else None)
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
                    or re.match(r"^(?:mark|choose|complete)\b", plain, re.I)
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
                heading, extra = part[2].strip(), ""
                if len(heading) > 90 and ". " in heading:
                    heading, _, extra = heading.partition(". ")
                section = add_part(part[1], heading or f"Phần {part[1]}")
                section["instructions"] = extra
                dropped += pending
                pending.clear()

                passage_end = group = question = target = None
                target = (section, "instructions")
            elif question and (
                END_LINE.fullmatch(plain)
                or (
                    SOLUTIONS_HEADING.fullmatch(plain)
                    and SOLVED_LINE.fullmatch(upcoming[position])
                    and any(
                        q["id"]
                        == str(int(SOLVED_LINE.fullmatch(upcoming[position])[1]))
                        for s in sections
                        for g in s["groups"]
                        for q in g["questions"]
                    )
                )
                or (
                    KEY_HEADING.fullmatch(plain)
                    and (plain.casefold().startswith("bảng") or plain.isupper())
                )
            ):
                finish()
                group = question = target = None
                tail = [line] if SOLUTIONS_HEADING.fullmatch(plain) else []
            elif (
                section
                and not section["groups"]
                and re.match(r"^hướng dẫn\s*:", plain, re.I)
            ):
                value = plain.split(":", 1)[1].strip()
                section["instructions"] = "\n".join(
                    v for v in (section.get("instructions", ""), value) if v
                )
                target = (section, "instructions")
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
                qid = str(int(start[1])) if start[1].isdigit() else start[1]
                if passage_end is not None and qid.isdigit() and int(qid) > passage_end:
                    passage_end = group = None
                note, body = (start[2] or "").strip(), start[3]
                pinned = marker.startswith("#")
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
                    "points": value[1].replace(",", ".") if value else None,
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
                            **({"fixed": True} if pinned else {}),
                        }
                    )
                else:
                    group["questions"].append(question)
                target = (question, "body")
            elif question and (shown := PICTURE_LINE.fullmatch(plain)):
                question["_picture"] = shown[1].upper()
                target = None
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
                    if kind in {"MT", "OR"} and not question.get("options"):
                        target = (question, "body")
                elif name in {"đáp án", "answer"}:
                    question["_answer"] = value
                elif name == "điểm":
                    labelled = SCORE_LABEL.fullmatch(value.strip())
                    question["points"] = (labelled[1] if labelled else value).replace(
                        ",", "."
                    )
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
                    if re.match(r"[*#]?[a-d]\)", plain):
                        question["_style"] = "lower"
                    entry = {
                        "id": letter.lower(),
                        "text": option[4].replace(MARKED, ""),
                        "_upper": letter.isupper(),
                        "_lead": plain.lstrip("*#")[:2] + " ",
                    }
                    if option[1] == "#":
                        # SmartTest: keep this option in place when mixing.
                        question["fixed"] = True
                    elif option[1]:
                        question.setdefault("_marked", []).append(entry["id"])
                question.setdefault(key, []).append(entry)
                target = (entry, "text")
            elif target:
                record, field = target
                if field == "instructions":
                    if plain:
                        record[field] = (record.get(field, "") + "\n" + line).strip()
                else:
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
        warnings, leftovers = _attach_tail(sections, tail)
        dropped += leftovers
    for s in sections:
        share = (
            each_by_part.get(s["id"]) or each_by_part.get(None) or meta.get("points")
        )
        s.setdefault("instructions", "")
        for g in s["groups"]:
            if "prompt" in g:
                g["prompt"] = g["prompt"].strip()
            for q in g["questions"]:
                if q["points"] is None:
                    q["points"] = (share or "1").replace(",", ".")
                if not q["body"] and re.search(
                    rf"\(\s*{re.escape(q['id'])}\s*\)", g.get("prompt", "")
                ):
                    q["body"] = f"Chỗ trống ({q['id']})"
                if not editing and re.search(
                    r"\[nghe\s*:", q["body"] + g.get("prompt", ""), re.I
                ):
                    notice = "Có bài nghe cần gắn tệp âm thanh."
                    if notice not in warnings:
                        warnings.append(notice)
    dropped = [re.sub(r"\s+", " ", item).strip() for item in dropped if item.strip()]
    if editing and dropped:
        raise PaperError(f"Dòng chưa thuộc câu nào: “{dropped[0][:80]}”.")
    if dropped:
        warnings.append(
            f"{len(dropped)} dòng ngoài câu hỏi chưa đưa vào đề: "
            + " · ".join(f"“{item[:70]}”" for item in dropped[:4])
            + ("…" if len(dropped) > 4 else "")
        )
    result = {"sections": sections, "scale10": False}
    if meta:
        result["_meta"] = meta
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
                return "".join(walk(child) for child in node)

            def shape(node):
                props = node.find(W + "rPr")

                def on(name):
                    found = props.find(W + name) if props is not None else None
                    return found is not None and found.get(W + "val") not in {
                        "none",
                        "0",
                        "false",
                    }

                align = props.find(W + "vertAlign") if props is not None else None
                return (
                    on("u"),
                    on("b"),
                    on("i"),
                    align.get(W + "val") if align is not None else "",
                )

            def flow(node, inherited=None):
                """Yield (text, shape) for every run of a paragraph."""
                for child in node:
                    if child.tag == W + "r":
                        yield walk(child), shape(child)
                    elif child.tag in {
                        W + "hyperlink",
                        W + "ins",
                        W + "smartTag",
                        W + "sdt",
                        W + "sdtContent",
                    }:
                        yield from flow(child)
                    elif child.tag != W + "pPr":
                        yield walk(child), None

            def paragraph(node):
                lead = number(node)
                runs = []
                for value, look in flow(node):
                    if not value:
                        continue
                    if runs and runs[-1][1] == look and look is not None:
                        runs[-1] = (runs[-1][0] + value, look)
                    else:
                        runs.append((value, look))
                whole = lead + "".join(value for value, _ in runs)
                label = re.match(
                    r"\s*(?:(?:câu|question|phần|bài)\s+\w+\s*(?:[(\[][^()\[\]]{1,40}[)\]])?\s*[.:)]|[A-Ha-h][.)]|[^:]{1,20}:)",
                    whole,
                    re.I,
                )
                skip = label.end() - len(lead) if label else 0
                solid = runs and all(
                    look and look[1] for value, look in runs if value.strip()
                )
                structural = is_marker(whole) and not OPTION_LINE.match(whole.strip())
                out, seen = [], 0
                for value, look in runs:
                    start, seen = seen, seen + len(value)
                    core = value.strip()
                    if look is None or not core or "![" in value:
                        out.append(value)
                        continue
                    before = value[: len(value) - len(value.lstrip())]
                    after = value[len(value.rstrip()) :]
                    underline, bold, italic, place = look
                    if place in {"superscript", "subscript"}:
                        raw = core.replace("−", "-").replace("$", "")
                        if not re.fullmatch(r"[A-Za-z0-9+\-=()]+", raw):
                            raw = chr(92) + "text{" + raw + "}"
                        sign = "^" if place == "superscript" else "_"
                        out.append(before + f"${sign}{{{raw}}}$" + after)
                        continue
                    opening = re.match(r"[A-H](?:$|[.)])|[a-d](?:$|\))", core)
                    if underline and opening:
                        out.append(before + MARKED + core + after)
                        continue
                    inside = start >= skip and not structural
                    if inside and underline and not opening:
                        core = f"<u>{core}</u>"
                    if inside and bold and not solid and not underline:
                        if not re.fullmatch(r"[A-H]\s*[.)]?", core):
                            core = f"**{core}**"
                    if inside and italic and not bold and not underline:
                        core = f"<i>{core}</i>"
                    out.append(before + core + after)
                return lead + "".join(out)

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
                            try:
                                image_urls[path] = save_image(archive.read(path))
                            except PictureError as error:
                                warnings.append(f"Có ảnh cần chèn lại. {error}")
                                return "[ẢNH WORD CẦN SỬA]"
                        return f"![Hình minh họa]({image_urls[path]})"
                    warnings.append("Có ảnh liên kết ngoài hoặc không đọc được.")
                    return "[ẢNH WORD CẦN SỬA]"
                return "".join(walk(child) for child in node)

            lines = []
            for item in doc.find(W + "body"):
                if item.tag == W + "p":
                    lines.append(paragraph(item))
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
    except PaperError:
        raise
    except (
        BadZipFile,
        EOFError,
        ET.ParseError,
        KeyError,
        RuntimeError,
        TypeError,
        ValueError,
        zlib.error,
    ) as err:
        raise PaperError(
            "Không đọc được tệp .docx. Hãy lưu lại bằng định dạng Word .docx."
        ) from err


def _markdown_bundle(raw, save_image):
    """Read a ZIP holding one Markdown exam and the pictures it links to."""
    from judge.utils.quiz_latex_import import project_entries, shrink_image

    entries = project_entries(raw)
    papers = [n for n in entries if n.lower().endswith((".md", ".txt"))]
    if len(papers) != 1 or any(n.lower().endswith(".tex") for n in entries):
        return None
    warnings, saved = [], {}
    try:
        source = entries[papers[0]].decode("utf-8-sig")
    except UnicodeDecodeError as err:
        raise PaperError("Tệp văn bản cần dùng mã hóa UTF-8.") from err
    folder = posixpath.dirname(papers[0])

    def picture(match):
        path = posixpath.normpath(posixpath.join(folder, match[2].strip()))
        if path not in entries:
            warnings.append(f"Chưa có ảnh {match[2].strip()} trong ZIP.")
            return "[ẢNH WORD CẦN SỬA]"
        if path not in saved:
            saved[path] = save_image(shrink_image(entries[path]))
        return f"![{match[1]}]({saved[path]})"

    source = re.sub(r"!\[([^\]]*)\]\((?!asset:|https?:)([^)\s]+)\)", picture, source)
    return source, list(dict.fromkeys(warnings))


def read_source(name, raw, save_image, main=None):
    limit = MAX_PROJECT if name.lower().endswith(".zip") else MAX_FILE
    if len(raw) > limit:
        raise PaperError(f"Tệp phải nhỏ hơn {limit // 1024 // 1024} MB.")
    ext = posixpath.splitext(name.lower())[1]
    if ext == ".pdf":
        from judge.utils.quiz_pdf_import import read_pdf

        return read_pdf(raw, save_image)
    if ext == ".zip" and (bundle := _markdown_bundle(raw, save_image)):
        return bundle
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
