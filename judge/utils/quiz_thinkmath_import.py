"""Read ThinkMath exports as data, without executing TeX or fetching remote URLs."""

import re
from decimal import Decimal
from urllib.parse import quote, urlsplit

from judge.utils.quiz_paper import MAX_QUESTIONS, PaperError


def command(raw, name, count, replace):
    from judge.utils.quiz_latex_import import group_at

    pattern = re.compile(r"\\" + re.escape(name) + r"\b\s*")
    out, at = [], 0
    for match in pattern.finditer(raw):
        if match.start() < at:
            continue
        values, end = [], match.end()
        for _ in range(count):
            value, end = group_at(raw, end)
            values.append(value)
        out.extend((raw[at : match.start()], replace(*values)))
        at = end
    return "".join(out) + raw[at:]


def environment(raw, name):
    found = []
    pattern = re.compile(r"\\begin\{" + name + r"\}(.*?)\\end\{" + name + r"\}", re.S)
    return pattern.sub(lambda m: found.append(m[1]) or "", raw), "\n\n".join(found)


def text(project, raw, location, issues, *, show_answers=False):
    def image(path, size, reference):
        path = path.strip()
        from posixpath import dirname, normpath, join

        for candidate in (normpath(join(dirname(location["file"]), path)), path):
            if candidate in project.image_refs:
                return r"\includegraphics{" + path + "}"
        # Keep the remote source as an actionable link, not an external image
        # silently presented as an attachment included in this ZIP.
        sources = re.findall(r"\\tmsrc\s*\{([^{}]+)\}", reference)
        link = next(
            (
                quote(u.strip(), safe=":/?&=%.~_@+-")
                for u in sources
                if urlsplit(u.strip()).scheme in {"http", "https"}
                and urlsplit(u.strip()).netloc
                and not any(c in u for c in "<>{}\r\n")
            ),
            "",
        )
        label = "[Cần bổ sung ảnh " + path + "]"
        issues.append("ZIP thiếu ảnh " + path + ". Cần bổ sung tệp ảnh trước khi giao.")
        return label + ("\n[Nguồn ảnh](" + link + ")" if link else "")

    raw = command(raw, "tmimage", 3, image)

    def missing_image(value):
        issues.append("Nguồn đã thiếu tệp ảnh tại vị trí " + value + ".")
        return "[Cần bổ sung ảnh " + value + "]"

    raw = command(raw, "tmmissingimage", 1, missing_image)
    raw = command(raw, "tmfrac", 2, lambda a, b: "(" + a + ")/(" + b + ")")
    raw = command(raw, "tmsqrt", 1, lambda a: "√(" + a + ")")
    raw = command(
        raw,
        "tmblank",
        1,
        lambda value: value if show_answers and value.strip() else "________",
    )
    raw = raw.replace(r"\tmnl", "\n")
    # Print-only math wrapping a line break is not a display formula.
    raw = re.sub(r"\$\s*\\\\\s*\$", "\n\n", raw)
    return project.convert(raw, location, issues)


def question(project, raw, number, metadata, location):
    from judge.utils.quiz_latex_import import group_at

    issues = []
    raw = project.clean_markers(raw)
    raw, answer = environment(raw, "tmanswer")
    raw, note = environment(raw, "tmnote")
    raw, solution = environment(raw, "tmsolution")
    note = "\n\n".join(v for v in (note, solution) if v.strip())
    raw, prompt = environment(raw, "tmfillprompt")
    raw, choices = environment(raw, "tmchoices")
    point = re.search(r"(?:^|,)\s*(\d+(?:\.\d+)?)\s+pt\b", metadata)
    q = {"id": number, "points": point[1] if point else "1", "source": location}
    if point and Decimal(point[1]).as_tuple().exponent < -2:
        issues.append(
            "Điểm nguồn có hơn hai chữ số thập phân; cần kiểm tra cách quy đổi điểm HNCode."
        )
    if choices:
        markers = list(re.finditer(r"\\tmchoice\s*\{([A-Z])\}", choices))
        options = []
        for i, m in enumerate(markers):
            end = markers[i + 1].start() if i + 1 < len(markers) else len(choices)
            options.append(
                {
                    "id": m[1].lower(),
                    "text": text(project, choices[m.end() : end], location, issues),
                }
            )
        value = answer.strip().upper()
        key = (
            re.findall(r"[A-Z]", value)
            if re.fullmatch(r"[A-Z](?:\s*[,;]\s*[A-Z])*", value)
            else []
        )
        q.update(
            kind="MA" if len(key) > 1 else "MC",
            options=options,
            key=[v.lower() for v in key],
        )
        if not key:
            issues.append(
                "Chưa đọc được đáp án chọn lựa từ nguồn; giữ riêng để bổ sung."
            )
    else:
        values = []
        for m in re.finditer(r"\\tmblank\b\s*", answer):
            value, _ = group_at(answer, m.end())
            value = text(project, value, location, issues).strip()
            if value.startswith("$") and value.endswith("$"):
                value = value.strip("$").strip()
            values.append(value)
        count = 0

        def blank(_):
            nonlocal count
            count += 1
            return f"[[{count}]]"

        template = command(prompt, "tmblank", 1, blank)
        if count:
            q.update(
                kind="FB",
                key=(
                    [[v] for v in values]
                    if len(values) == count and all(values)
                    else None
                ),
                partial=True,
            )
            raw += "\n\n" + template
            if q["key"] is None:
                issues.append(
                    "Số ô trả lời và đáp án nguồn chưa khớp hoặc còn trống; không tự đoán đáp án."
                )
        else:
            q.update(
                kind="SA", key=[[values[0]]] if len(values) == 1 and values[0] else None
            )
            if q["key"] is None:
                issues.append(
                    "Nguồn chưa có cấu trúc đáp án hợp lệ. Cần bổ sung trước khi giao."
                )
    q["body"] = text(project, raw, location, issues)
    q["explanation"] = text(project, note, location, issues, show_answers=True)
    if not q.get("key") and answer.strip():
        q["explanation"] += "\n\n**Đáp án nguồn cần rà:**\n" + text(
            project, answer, location, issues, show_answers=True
        )
    if issues:
        q["import_issues"] = list(dict.fromkeys(issues))
    return q


def parse_thinkmath(project, source, body, offset):
    from judge.utils.quiz_latex_import import group_at

    sections, section, skip, count = [], None, 0, 0
    source_parts = []
    _, intro = environment(body, "tmintro")
    intro = text(project, intro, {"file": project.main, "line": 1}, project.warnings)
    markers = re.finditer(r"\\tmproblemset\b\s*|\\begin\{tmquestion\}\s*", body)
    for marker in markers:
        if marker.start() < skip:
            continue
        first, end = group_at(body, marker.end())
        second, end = group_at(body, end)
        location = project.location(source, offset + marker.start())
        if marker[0].startswith(r"\tmproblemset"):
            if len(sections) >= 24:
                raise PaperError("Một đề tối đa 24 phần; chọn từng bộ đề để nhập.")
            section = {
                "id": f"S{len(sections)+1}",
                "title": text(project, first, location, project.warnings)[:255],
                "instructions": intro,
                "groups": [],
            }
            sections.append(section)
            source_parts.append(
                {
                    "title": project.clean_markers(first),
                    "metadata": project.clean_markers(second),
                }
            )
            continue
        stop = body.find(r"\end{tmquestion}", end)
        if stop < 0:
            raise PaperError("Câu ThinkMath thiếu dòng đóng tmquestion.")
        skip = stop + len(r"\end{tmquestion}")
        count += 1
        if count > MAX_QUESTIONS:
            raise PaperError(f"Mỗi đề tối đa {MAX_QUESTIONS} câu.")
        if section is None:
            section = {
                "id": "S1",
                "title": "Phần 1",
                "instructions": intro,
                "groups": [],
            }
            sections.append(section)
        number = first.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", number):
            number = str(count)
        existing = {q["id"] for g in section["groups"] for q in g["questions"]}
        if number in existing:
            raise PaperError("Trùng số câu trong cùng bộ đề ThinkMath.")
        try:
            q = question(project, body[end:stop], number, second, location)
        except PaperError as error:
            if str(error).startswith("Macro LaTeX"):
                raise
            # Malformed braces in one exported template must not drop the rest
            # of the paper, nor expose its source answers to students.
            stem = project.clean_markers(body[end:stop])
            private = []
            for env in ("tmanswer", "tmnote", "tmsolution"):
                stem, value = environment(stem, env)
                if value.strip():
                    private.append(value)
            point = re.search(r"(?:^|,)\s*(\d+(?:\.\d+)?)\s+pt\b", second)
            q = {
                "id": number,
                "kind": "SA",
                "key": None,
                "points": point[1] if point else "1",
                "source": location,
                "body": stem.strip(),
                "explanation": "\n\n".join(private),
                "import_issues": [
                    "Nguồn có cấu trúc chưa đọc được: "
                    + str(error)
                    + ". Đã giữ nguyên nội dung và tách riêng đáp án để rà."
                ],
            }
        section["groups"].append(
            {"id": f'g{len(section["groups"])+1}', "prompt": "", "questions": [q]}
        )
    if not count:
        raise PaperError("Không tìm thấy câu ThinkMath trong file đã chọn.")
    sections = [s for s in sections if s["groups"]]
    project.warnings.append(
        "Đã giữ điểm gốc của từng câu. Trọng số bộ đề, thời lượng, lượt làm và lịch thi trong nguồn ThinkMath chưa tự áp dụng; kiểm tra Thiết lập và lần giao."
    )
    return {
        "sections": sections,
        "scale10": False,
        "_tikz": project.codes,
        "_source": {
            "format": "latex",
            "main": project.main,
            "files": {**project.sources, **project.extra},
            "images": project.image_refs,
            "thinkmath_parts": source_parts,
        },
    }
