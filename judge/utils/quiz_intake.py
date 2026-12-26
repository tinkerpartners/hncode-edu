"""Check and repair exam text before it becomes questions.

The text is cut into blocks (opening, part, passage, question, ending). Joining
the blocks with a newline always gives back the exact text.
"""

import re
import unicodedata

from judge.utils.quiz_paper import KINDS, PaperError, normalize_question
from judge.utils.quiz_paper_import import (
    BARE_LINE,
    CHOSEN_LINE,
    END_LINE,
    FIELD_LINE,
    INLINE_FILL,
    KEY_HEADING,
    MARKED,
    PART_LINE,
    PASSAGE_LINE,
    PASSAGE_RANGE,
    QUESTION_LINE,
    SCORED_LINE,
    SOLUTION_LINE,
    SOLUTIONS_HEADING,
    SOLVED_LINE,
    TAGS,
    _key_table,
    apply_key,
    format_key,
    open_key_list,
    parse_markdown,
)

MAX_TEXT = 400000
MAX_KEY = 60000
STARRED = re.compile(r"(^\s*|(?<=\s))[*#](?=[A-Ha-h][.)]\s*\S)", re.M)


def clean_source(text):
    """Show Word's underlined answer letters as the written star."""
    text = re.sub(MARKED + r"(?=[A-Ha-h][.)])", "*", text)
    text = text.replace(MARKED, "").replace("\r\n", "\n").replace("\r", "\n")
    return open_key_list(text)


def _marker(line):
    line = re.sub(r"^#{1,6}\s+", "", unicodedata.normalize("NFC", line.strip()))
    line = re.sub(r"^\*\*([^*]+?[:.)])\*\*\s*", r"\1 ", line).strip()
    return re.sub(
        r"^(?:\*\*)?(#?(?:câu|question|phần)\s+[^*<]{1,60}?[.:)])(?:\*\*)\s*",
        r"\1 ",
        line,
        flags=re.I,
    ).strip()


def _advanced(lines):
    """Files written with @question commands hold their own structure."""
    for line in lines:
        marker = _marker(line)
        if re.match(r"@(?:section|question|scale10)\b", marker):
            return True
        if QUESTION_LINE.match(marker) or PART_LINE.match(marker):
            return False
    return False


def split_blocks(text):
    lines = text.split("\n")
    blocks = [{"kind": "head", "label": "Đầu đề", "rows": []}]
    ended = _advanced(lines)
    fenced = False
    seen = set()
    for at, line in enumerate(lines):
        marker = _marker(line)
        plain = TAGS.sub("", marker).strip()
        if marker.startswith("```"):
            fenced = not fenced
        kind, label = None, ""
        if not fenced and not ended:
            part = PART_LINE.fullmatch(plain)
            start = (
                QUESTION_LINE.fullmatch(marker)
                or SCORED_LINE.fullmatch(marker)
                or BARE_LINE.fullmatch(marker)
            )
            following = next((v for v in lines[at + 1 : at + 6] if v.strip()), "")
            solved = SOLVED_LINE.fullmatch(TAGS.sub("", _marker(following)).strip())
            if part:
                kind, label = "part", f"Phần {part[1]}"
            elif start:
                kind, label = "question", str(int(start[1]))
                seen.add(label)
            elif seen and (
                END_LINE.fullmatch(plain)
                or (
                    KEY_HEADING.fullmatch(plain)
                    and (plain.casefold().startswith("bảng") or plain.isupper())
                )
                or (
                    SOLUTIONS_HEADING.fullmatch(plain)
                    and solved
                    and str(int(solved[1])) in seen
                )
            ):
                kind, label, ended = "end", "Cuối đề", True
            elif re.match(r"^ngữ liệu\s*:", marker, re.I) or (
                PASSAGE_RANGE.search(plain)
                and (
                    PASSAGE_LINE.match(plain)
                    or re.match(r"^(?:từ|from|questions?|complete)\b", plain, re.I)
                )
            ):
                kind, label = "passage", "Ngữ liệu"
        if kind:
            blocks.append({"kind": kind, "label": label, "rows": []})
        blocks[-1]["rows"].append(line)
    return [
        {"kind": b["kind"], "label": b["label"], "text": "\n".join(b["rows"])}
        for b in blocks
        if b["rows"]
    ]


def join_blocks(blocks):
    return "\n".join(b["text"] for b in blocks)


def _issue(q):
    if q.get("import_issues"):
        return q["import_issues"][0]
    try:
        normalize_question({k: v for k, v in q.items() if k != "import_issues"})
    except PaperError as error:
        return str(error)
    except (TypeError, KeyError, AttributeError):
        return "Cấu trúc câu hỏi không hợp lệ."
    return ""


def _describe(q):
    def items(name):
        return [
            {"id": str(o.get("id", "")), "text": str(o.get("text", ""))}
            for o in q.get(name) or []
        ]

    return {
        "kind": q.get("kind", ""),
        "type": KINDS.get(q.get("kind"), ""),
        "body": q.get("body", ""),
        "options": items("options"),
        "targets": items("targets"),
        "key": format_key(q),
        "explanation": q.get("explanation", ""),
        "points": str(q.get("points", "")),
    }


def _all(data):
    return [q for s in data["sections"] for g in s["groups"] for q in g["questions"]]


def read_alone(text):
    """The single question a block holds."""
    found = _all(parse_markdown(f"Phần X. X\n{text}"))
    if len(found) != 1:
        raise PaperError("Khối này không phải đúng một câu.")
    return found[0]


def inspect(text, key=""):
    if len(text) > MAX_TEXT:
        raise PaperError("Nội dung vượt 400.000 ký tự. Chia thành các tệp nhỏ hơn.")
    blocks = split_blocks(text)
    rows = [b for b in blocks if b["kind"] == "question"]
    error, warnings, found = "", [], None
    try:
        data = parse_markdown(text)
        warnings += data.get("_warnings", [])
        if key.strip():
            try:
                apply_key(data, key)
            except PaperError as problem:
                warnings.append(f"Đáp án rời: {problem}")
        found = _all(data)
    except PaperError as problem:
        error = str(problem)
        place = re.match(r"Dòng (\d+):\s*(.*)", error, re.S)
        if place:
            last = 0
            for block in blocks:
                last += block["text"].count("\n") + 1
                if int(place[1]) <= last:
                    block["issue"] = place[2]
                    break
    matched = found is not None and len(found) == len(rows)
    for at, block in enumerate(rows):
        try:
            q = found[at] if matched else read_alone(block["text"])
            block["question"] = _describe(q)
            block.setdefault("issue", _issue(q))
            if block["issue"] and q.get("kind") != "ES" and not q.get("key"):
                # A missing key belongs to answer checking only when the
                # question itself has a usable structure.
                from judge.utils.quiz_ai import _draft_question

                try:
                    _draft_question(q)
                except (PaperError, TypeError, KeyError, AttributeError):
                    pass
                else:
                    if not q.get("import_issues"):
                        block["issue_type"] = "answer"
        except PaperError as problem:
            block.setdefault("issue", re.sub(r"^Dòng \d+:\s*", "", str(problem)))
    if found is not None and not matched:
        # Files with their own commands have no question blocks to point at.
        bad = [(q.get("id", ""), _issue(q)) for q in found]
        warnings += [f"Câu {i}: {t}" for i, t in bad if t][:12]
    return {
        "blocks": blocks,
        "count": len(found) if found is not None else len(rows),
        "error": error,
        "warnings": warnings[:20],
    }


def needs_review(text, key=""):
    report = inspect(text, key)
    return bool(
        report["error"]
        or report["warnings"]
        or any(b.get("issue") for b in report["blocks"])
    )


def set_answer(text, value):
    """Write one question's answer into its own text."""
    value = " ".join(str(value).split())
    if len(value) > 2000:
        raise PaperError("Đáp án quá dài.")
    fills = INLINE_FILL.findall(text)
    if fills and fills != [str(i + 1) for i in range(len(fills))]:
        parts = re.split(r"\s+;\s+", value)
        if len(parts) != len(fills) or not all(p.strip() for p in parts):
            raise PaperError(
                f"Câu có {len(fills)} ô. Ghi đủ {len(fills)} đáp án, cách nhau bằng ;"
            )
        queue = iter(parts)
        return INLINE_FILL.sub(lambda m: f"[[{next(queue).strip()}]]", text)
    rows, at, fenced = [], None, False
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            fenced = not fenced
        plain = TAGS.sub("", _marker(line)).strip()
        field = None if fenced else FIELD_LINE.fullmatch(plain)
        if field and field[1].casefold() in {"đáp án", "answer"}:
            continue
        explains = not fenced and (
            SOLUTION_LINE.fullmatch(plain)
            or (field and field[1].casefold() in {"giải thích", "lời giải"})
        )
        if at is None and not fenced and CHOSEN_LINE.fullmatch(plain):
            continue
        if at is None and explains:
            at = len(rows)
        rows.append(line if fenced or at is not None else STARRED.sub(r"\1", line))
    if at is None:
        at = len(rows)
        while at > 1 and not rows[at - 1].strip():
            at -= 1
    if value:
        rows.insert(at, f"Đáp án: {value}")
    return "\n".join(rows)


def read_answers(raw):
    """Numbered answers such as "1A 2B", "Câu 3: 12,5" or a table."""
    lines = [v for v in str(raw).splitlines() if v.strip()]
    lines = [v for v in lines if not re.fullmatch(r"[-:| ]+", v.strip())]
    result, table = {}, []
    for at, line in enumerate(lines):
        row = re.fullmatch(
            r"\|?\s*(?:câu\s+)?(\d{1,3})\s*\|\s*([^|]+?)\s*\|?", line.strip(), re.I
        )
        # Two numbers over two letters are a table lying on its side.
        below = lines[at + 1] if at + 1 < len(lines) else ""
        sideways = re.fullmatch(r"\|?\s*[A-Ha-h]\s*\|\s*[A-Ha-h]\s*\|?", below.strip())
        if row and not (row[2].isdigit() and sideways):
            result[row[1]] = row[2]
        else:
            table.append(line)
    pairs, rest = _key_table(table)
    result.update(pairs)
    for line in rest:
        line = line.strip().strip("|").strip()
        if re.fullmatch(r"(?:mã\s+)?câu\s*\|\s*đáp án", line, re.I):
            continue
        found = re.fullmatch(
            r"(?:câu\s+)?(\d{1,3})(?:\s*[|.):\-–]\s*|\s+)(\S.*)", line, re.I
        )
        if not found:
            raise PaperError(f"Không đọc được dòng đáp án “{line[:60]}”.")
        result[found[1]] = found[2].strip()
    if not result:
        raise PaperError("Chưa có đáp án nào. Ví dụ: 1A 2B hoặc Câu 3: 12,5")
    return {str(int(k)): v for k, v in result.items()}


def set_answers(text, answers):
    blocks = split_blocks(text)
    known = {}
    for block in blocks:
        if block["kind"] == "question":
            known.setdefault(block["label"], []).append(block)
    missing = [k for k in answers if k not in known]
    if missing:
        raise PaperError("Không có câu " + ", ".join(missing[:8]) + " trong phần này.")
    twice = [k for k in answers if len(known[k]) > 1]
    if twice:
        raise PaperError(f"Nhiều phần cùng có câu {twice[0]}. Sửa theo từng phần.")
    for label, value in answers.items():
        known[label][0]["text"] = set_answer(known[label][0]["text"], value)
    return join_blocks(blocks)
