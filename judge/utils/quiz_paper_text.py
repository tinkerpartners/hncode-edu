"""Show a Quiz draft as plain exam text and read the edited text back.

The text is a view of the same draft. A question whose text did not change keeps
its stored object untouched, so settings the text cannot show are never lost.
"""

import re
from copy import deepcopy

from judge.utils.quiz_paper import PaperError
from judge.utils.quiz_paper_import import is_marker, parse_plain

KEEP = "[giữ nguyên câu này]"
CORE = ("kind", "points", "body", "key", "explanation", "tolerance")


def _number(value):
    return str(value).strip().replace(".", ",")


def _lines(value, prompt=False):
    """Content lines, with a backslash before any line that looks like structure."""
    return [
        "\\" + line if is_marker(line, prompt) else line
        for line in str(value or "").strip().split("\n")
    ]


def _letters(items):
    return [chr(65 + i) for i in range(len(items))]


def _plain_choice(line):
    """Sentences a. b. c. need no backslash next to the choices A. B. C."""
    return bool(re.match(r"[a-h]\. ", line.strip()))


def _question(q, default, strict=False):
    points = _number(q.get("points", "1"))
    score = "" if points == default else f" ({points} điểm)"
    kind, key = q.get("kind"), q.get("key")
    options = q.get("options") or []
    body = str(q.get("body") or "").strip()
    rows, tail = [], []
    if kind == "FB" and isinstance(key, list):
        blanks = re.findall(r"\[\[(\d{1,2})\]\]", body)
        if sorted(blanks, key=int) == [str(i + 1) for i in range(len(key))]:
            body = re.sub(
                r"\[\[(\d{1,2})\]\]",
                lambda m: "[[" + " / ".join(key[int(m[1]) - 1]) + "]]",
                body,
            )
        else:
            rows.append("Loại: Điền khuyết")
            tail.append("Đáp án: " + " ; ".join(" / ".join(v) for v in key))
    elif kind == "FB":
        rows.append("Loại: Điền khuyết")
    ids = [o["id"] for o in options]
    bare = bool(options) and [o["text"] for o in options] == _letters(options)
    if kind in {"MC", "MA"}:
        chosen = key if isinstance(key, list) else []
        if kind == "MA" and (len(chosen) < 2 or bare):
            rows.append("Loại: Chọn nhiều")
        if bare:
            rows.append(f"Phương án trong hình: A-{_letters(options)[-1]}")
            if chosen:
                tail.append(
                    "Đáp án: "
                    + ", ".join(_letters(options)[ids.index(c)] for c in chosen)
                )
        else:
            for letter, option in zip(_letters(options), options):
                first, *more = _lines(option["text"])
                mark = "*" if option["id"] in chosen else ""
                rows += [f"{mark}{letter}. {first}"] + more
    elif kind == "TG":
        values = key if isinstance(key, dict) else {}
        for letter, option in zip("abcd", options):
            first, *more = _lines(option["text"])
            mark = "*" if values.get(option["id"]) is True else ""
            rows += [f"{mark}{letter}) {first}"] + more
        if len(values) == len(options) and not any(values.values()):
            tail.append("Đáp án: " + ", ".join("S" for _ in options))
    elif kind == "TF":
        rows.append("Loại: Đúng/sai")
        if key:
            tail.append("Đáp án: " + ("Đúng" if key[0] == "true" else "Sai"))
    elif kind == "SA":
        rows.append("Loại: Trả lời ngắn")
        if key:
            tail.append("Đáp án: " + " / ".join(key[0]))
    elif kind == "NU":
        rows.append("Loại: Đáp số")
        if key not in (None, ""):
            extra = q.get("tolerance")
            wide = f" ± {_number(extra)}" if extra not in (None, "", "0", 0) else ""
            tail.append("Đáp án: " + _number(key) + wide)
    elif kind == "ES":
        rows.append("Loại: Tự luận")
    elif kind == "OR":
        rows.append("Loại: Sắp xếp")
        texts = {o["id"]: o["text"] for o in options}
        order = key if isinstance(key, list) and sorted(key) == sorted(ids) else ids
        rows += [f"{i}. {texts[c]}" for i, c in enumerate(order, 1)]
    elif kind == "MT":
        rows.append("Loại: Ghép cặp")
        targets = {t["id"]: t["text"] for t in q.get("targets") or []}
        values = key if isinstance(key, dict) else {}
        for option in options:
            rows.append(f"{option['text']} = {targets[values[option['id']]]}")
    # The first line follows "Câu 1." and cannot be taken for structure.
    first, *more = body.split("\n")
    relaxed = not strict and kind in {"MC", "MA"} and not bare
    more = [
        (
            line
            if not is_marker(line) or (relaxed and _plain_choice(line))
            else "\\" + line
        )
        for line in more
    ]
    head = f"Câu {q['id']}{score}. {first}".rstrip()
    out = [head] + more + rows + tail
    if str(q.get("explanation") or "").strip():
        note = _lines(q["explanation"])
        if not strict:
            # Choices are not read inside a solution.
            note = [
                line[1:] if line[:1] == chr(92) and _plain_choice(line[1:]) else line
                for line in note
            ]
        out += ["Lời giải"] + note
    return "\n".join(out)


def _core(q):
    """Compare questions by what the text can show, with options by position."""
    options = [o["id"] for o in q.get("options") or []]
    targets = [t["id"] for t in q.get("targets") or []]
    key = q.get("key")
    texts = [str(o["text"]).strip() for o in q.get("options") or []]
    if q.get("kind") == "TF":
        options, texts = [], []
    if (
        q.get("kind") == "OR"
        and isinstance(key, list)
        and sorted(key) == sorted(options)
    ):
        texts = [texts[options.index(c)] for c in key]
        key = list(range(len(key)))
    elif q.get("kind") == "OR" and not key:
        key = list(range(len(options)))
    elif isinstance(key, dict):
        key = {
            options.index(k): (targets.index(v) if v in targets else v)
            for k, v in key.items()
            if k in options
        }
    elif isinstance(key, list) and q.get("kind") in {"MC", "MA"}:
        key = sorted(options.index(c) for c in key if c in options)
    elif q.get("kind") == "NU" and key not in (None, ""):
        key = _number(key)
    return {
        "kind": q.get("kind"),
        "points": _number(q.get("points", "1")),
        "body": str(q.get("body") or "").strip(),
        "explanation": str(q.get("explanation") or "").strip(),
        "tolerance": _number(q.get("tolerance") or "0"),
        "options": texts,
        "targets": [str(t["text"]).strip() for t in q.get("targets") or []],
        "key": key or None,
    }


def _clean(q):
    return {k: v for k, v in q.items() if not k.startswith("_")}


def question_text(q, default="1"):
    """Text of one question, or a keep mark when the text cannot carry it."""
    for strict in (False, True):
        try:
            text = _question(q, default, strict)
            data = parse_plain(
                f"Phần X. X\nĐiểm mỗi câu: {default}\n{text}", editing=True
            )
            found = [x for g in data["sections"][0]["groups"] for x in g["questions"]]
            if (
                len(found) == 1
                and found[0]["id"] == q["id"]
                and _core(found[0]) == _core(q)
            ):
                return text
        except (
            PaperError,
            KeyError,
            ValueError,
            TypeError,
            AttributeError,
            IndexError,
        ):
            continue
    return f"Câu {q['id']}. {KEEP}"


def _is_cluster(group):
    return bool(
        group.get("prompt")
        or group.get("title")
        or len(group.get("questions", [])) != 1
    )


def write_text(sections):
    parts = []
    try:
        for section in sections:
            points = [
                _number(q.get("points", "1"))
                for g in section["groups"]
                for q in g["questions"]
            ]
            default = max(set(points), key=points.count) if points else "1"
            rows = [f"Phần {section['id']}. {section.get('title') or ''}".rstrip()]
            rows.append(f"Điểm mỗi câu: {default}")
            if str(section.get("instructions") or "").strip():
                first, *more = _lines(section["instructions"])
                rows += [f"Hướng dẫn: {first}"] + more
            for group in section["groups"]:
                cluster = _is_cluster(group)
                if cluster:
                    first, *more = _lines(group.get("prompt"), prompt=True)
                    rows += ["", f"Ngữ liệu: {first}".rstrip()] + more
                for q in group["questions"]:
                    rows += ["", question_text(q, default)]
                if cluster:
                    rows += ["", "Hết ngữ liệu"]
            parts.append("\n".join(rows))
    except (KeyError, TypeError, AttributeError) as error:
        raise PaperError("Bản nháp có phần bị lỗi cấu trúc.") from error
    return "\n\n".join(parts) + "\n"


def _merge(old, new):
    """Apply the edited text to a stored question, keeping what text cannot show."""
    if new["body"].strip() == KEEP or _core(old) == _core(new):
        return deepcopy(old)
    merged = deepcopy(old)
    if old.get("kind") != new["kind"]:
        for field in (
            "options",
            "targets",
            "key",
            "tolerance",
            "decimals",
            "ladder",
            "rule",
            "files",
        ):
            merged.pop(field, None)
    for field in CORE:
        if field in new:
            merged[field] = new[field]
        elif field in {"key", "explanation"}:
            merged.pop(field, None)
    for field in ("options", "targets"):
        fresh = new.get(field)
        if fresh is None:
            if field in merged and new["kind"] != "TF":
                merged.pop(field)
            continue
        kept = old.get(field) or []
        if (
            new["kind"] == old.get("kind")
            and len(kept) == len(fresh)
            and new["kind"] != "OR"
        ):
            names = {f["id"]: k["id"] for f, k in zip(fresh, kept)}
            merged[field] = [{"id": names[f["id"]], "text": f["text"]} for f in fresh]
            key = merged.get("key")
            if (
                field == "options"
                and isinstance(key, list)
                and new["kind"] in {"MC", "MA"}
            ):
                merged["key"] = [names.get(c, c) for c in key]
            elif field == "options" and isinstance(key, dict):
                merged["key"] = {names.get(c, c): v for c, v in key.items()}
            elif field == "targets" and isinstance(key, dict):
                merged["key"] = {c: names.get(v, v) for c, v in key.items()}
        else:
            merged[field] = fresh
    if new.get("tags"):
        merged["tags"] = new["tags"]
    return merged


def read_text(source, old):
    """Return sections from edited text, matched to the sections it came from."""
    if not source.strip():
        raise PaperError("Nội dung đang trống.")
    data = parse_plain(source, editing=True)
    try:
        known = {s["id"].casefold(): s for s in old}
        questions = {
            (s["id"].casefold(), q["id"]): (q, g)
            for s in old
            for g in s["groups"]
            for q in g["questions"]
        }
    except (KeyError, TypeError, AttributeError) as error:
        raise PaperError("Bản nháp có phần bị lỗi cấu trúc.") from error
    if len(old) == 1 and len(data["sections"]) == 1:
        # Renaming the code of the only section keeps its questions.
        only, renamed = old[0], data["sections"][0]
        if renamed["id"].casefold() not in known:
            known[renamed["id"].casefold()] = only
            for (_, qid), value in list(questions.items()):
                questions[(renamed["id"].casefold(), qid)] = value
    sections, seen, added = [], set(), 0
    for section in data["sections"]:
        sid = section["id"].casefold()
        base = {k: deepcopy(v) for k, v in known.get(sid, {}).items() if k != "groups"}
        base.update(
            id=section["id"],
            title=section["title"],
            instructions=section.get("instructions", ""),
            groups=[],
        )
        used = set()
        for group in section["groups"]:
            origin, fresh = None, []
            for q in group["questions"]:
                match = questions.get((sid, q["id"]))
                if match:
                    seen.add(id(match[0]))
                    origin = origin or match[1]
                    fresh.append(_merge(match[0], q))
                elif q["body"].strip() == KEEP:
                    raise PaperError(
                        f"Câu {q['id']} không còn câu gốc để giữ. Viết lại nội dung câu."
                    )
                else:
                    added += 1
                    fresh.append(_clean(q))
            cluster = "prompt" in group
            if not fresh and not cluster:
                continue
            entry = {"id": "", "title": "", "prompt": group.get("prompt", "")}
            if origin and _is_cluster(origin) == (cluster or len(fresh) > 1):
                entry.update(
                    {
                        k: v
                        for k, v in origin.items()
                        if k in {"id", "title", "fixed", "audio"}
                    }
                )
            elif group.get("fixed"):
                entry["fixed"] = True
            if not entry["id"] or entry["id"] in used:
                taken = used | {g["id"] for g in known.get(sid, {}).get("groups", [])}
                number = 1
                while f"g{number}" in taken:
                    number += 1
                entry["id"] = f"g{number}"
            used.add(entry["id"])
            entry["questions"] = fresh
            base["groups"].append(entry)
        sections.append(base)
    removed = [
        f"{sid.upper()}/{qid}"
        for (sid, qid), (q, _) in questions.items()
        if id(q) not in seen
    ]
    removed = list(dict.fromkeys(removed))
    return {"sections": sections, "removed": removed, "added": added}
