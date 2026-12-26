from decimal import Decimal

from judge.utils.quiz_paper import (
    KINDS,
    kind_labels,
    PaperError,
    normalize_paper,
    normalize_question,
    quiz_labels,
)
from judge.utils.quiz_paper_import import format_key, key_label, set_answer_key


def review_rows(paper, defaults):
    rows = []
    ordinal = 0
    types = kind_labels()
    for si, section in enumerate(paper["sections"]):
        for gi, group in enumerate(section["groups"]):
            questions = group["questions"]
            part = section.get("title") or section["id"]
            single = len(questions) == 1 and not group.get("prompt")
            kind = questions[0]["kind"] if single else ""
            hint = group.get("title") or (
                questions[0].get("body", "") if questions else ""
            )
            row = {
                "index": len(rows),
                "title": (
                    hint.strip().splitlines()[0][:140]
                    if hint.strip()
                    else "Cụm ngữ liệu"
                ),
                "part": part,
                "part_id": section["id"],
                "prompt": group.get("prompt", ""),
                "group_title": group.get("title", ""),
                "audio": bool(group.get("audio")),
                "kind": kind,
                "type": types.get(kind, f"Cụm {len(questions)} câu"),
                "items": [],
                "error": "",
                "points": None,
            }
            prepared = []
            for qi, question in enumerate(questions):
                ordinal += 1
                copy = {
                    **question,
                    **{
                        name: value
                        for name, value in defaults.items()
                        if not question.get(name)
                    },
                }
                prepared.append(copy)
                detail = {
                    "ordinal": ordinal,
                    "source": question.get("source"),
                    "ref": f"{si}.{gi}.{qi}",
                    "id": question.get("id", ""),
                    "kind": question.get("kind", ""),
                    "body": question.get("body", ""),
                    "explanation": question.get("explanation", ""),
                    "import_issues": question.get("import_issues", []),
                    "points": question.get("points", "1"),
                    "key_text": format_key(question),
                    "key_shown": key_label(question),
                    "options": question.get("options", []),
                    "targets": question.get("targets", []),
                    "error": "",
                }
                try:
                    normalize_question(copy)
                except (PaperError, TypeError, AttributeError) as err:
                    detail["error"] = (
                        str(err)
                        if isinstance(err, PaperError)
                        else "Cấu trúc câu hỏi không hợp lệ."
                    )
                    if not row["error"]:
                        row["error"] = f"Câu {detail['id']} — {detail['error']}"
                row["items"].append(detail)
            if not row["error"]:
                try:
                    item, _, total = normalize_paper(
                        {
                            "sections": [
                                {
                                    **section,
                                    "groups": [{**group, "questions": prepared}],
                                }
                            ]
                        },
                        allow_zero_total=True,
                    )
                    row.update(
                        data=item,
                        points=total,
                        labels=quiz_labels(prepared[0]) if single else defaults,
                    )
                except (PaperError, TypeError, AttributeError) as err:
                    row["error"] = (
                        str(err)
                        if isinstance(err, PaperError)
                        else "Cấu trúc cụm không hợp lệ."
                    )
            rows.append(row)
    return rows


def review_totals(rows):
    return {
        "valid": sum(not row["error"] for row in rows),
        "questions": sum(len(row["items"]) for row in rows),
        "parts": len({row["part_id"] for row in rows}),
        "passages": sum(
            bool(row["prompt"] or row["group_title"] or len(row["items"]) > 1)
            for row in rows
        ),
        "audio": sum(row["audio"] for row in rows),
        "points": sum(
            (row["points"] for row in rows if row["points"] is not None), Decimal(0)
        ),
    }


def update_import_question(
    paper,
    reference,
    raw_points,
    answer,
    new_kind,
    *,
    body=None,
    explanation=None,
    reviewed=False,
    option_texts=None,
    target_texts=None,
):
    parts = reference.split(".")
    if len(parts) != 3 or any(
        not part.isascii() or not part.isdecimal() or len(part) > 3 for part in parts
    ):
        raise PaperError("Không tìm được câu cần sửa.")
    try:
        si, gi, qi = map(int, parts)
        question = paper["sections"][si]["groups"][gi]["questions"][qi]
    except (IndexError, TypeError, KeyError) as err:
        raise PaperError("Không tìm được câu cần sửa.") from err
    updated = {**question, "points": raw_points}
    if body is not None:
        updated["body"] = body
    if explanation is not None:
        updated["explanation"] = explanation
    if reviewed:
        updated.pop("import_issues", None)
    for field, values in (("options", option_texts), ("targets", target_texts)):
        if values is not None:
            entries = question.get(field, [])
            if len(values) != len(entries):
                raise PaperError(
                    "Danh sách lựa chọn vừa thay đổi. Đọc lại bảng trước khi sửa."
                )
            updated[field] = [
                {**entry, "text": value} for entry, value in zip(entries, values)
            ]
    if new_kind not in KINDS:
        raise PaperError("Chọn dạng câu hợp lệ.")
    if new_kind != question.get("kind"):
        updated["kind"] = new_kind
    updated.pop("_infer_choice", None)
    if new_kind == "ES":
        updated.pop("key", None)
    else:
        set_answer_key(updated, answer, normalize_letters=True)
    normalize_question(updated)
    question.clear()
    question.update(updated)
