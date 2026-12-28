import json
import random
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from itertools import chain

from django.utils.translation import gettext

KINDS = {
    "MC": "Chọn một đáp án",
    "MA": "Chọn nhiều đáp án",
    "TF": "Đúng / Sai",
    "TG": "Đúng / Sai theo cụm",
    "FB": "Điền khuyết",
    "SA": "Trả lời ngắn",
    "NU": "Đáp số",
    "MT": "Ghép cặp",
    "OR": "Sắp xếp",
    "ES": "Tự luận",
}


def kind_labels():
    return {key: gettext(label) for key, label in KINDS.items()}


IDENT = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
NUMBER = re.compile(r"[+-]?(?:[0-9]{1,24}(?:[.,][0-9]{1,16})?|[.,][0-9]{1,16})\Z")
ASSET = re.compile(r"asset:([a-f0-9-]{36})")
MAX_QUESTIONS = 200
CENT = Decimal("0.01")
ZERO = Decimal(0)
LADDER = (ZERO, Decimal(".10"), Decimal(".25"), Decimal(".50"), Decimal(1))


class PaperError(ValueError):
    pass


class PictureError(PaperError):
    """One picture is unusable; the rest of a document may still be read."""


def number(value):
    raw = str(value).strip().replace("−", "-")
    if not NUMBER.fullmatch(raw):
        raise PaperError("Nhập một số hợp lệ, dùng dấu phẩy hoặc dấu chấm thập phân.")
    return Decimal(raw.replace(",", "."))


def points(value):
    result = number(value)
    if not ZERO <= result <= 1000 or result != result.quantize(CENT):
        raise PaperError("Điểm phải từ 0 đến 1000, tối đa hai chữ số thập phân.")
    return result.quantize(CENT)


def text(value, limit=12000, required=False):
    if (
        not isinstance(value, str)
        or len(value) > limit
        or (required and not value.strip())
    ):
        raise PaperError("Nội dung bắt buộc hoặc vượt giới hạn ký tự.")
    return value.strip()


def quiz_labels(values):
    """Normalize optional subject, topic and comma-separated tags."""
    labels = {
        name: " ".join(
            unicodedata.normalize("NFC", text(values.get(name, ""), 100)).split()
        )
        for name in ("subject", "topic")
    }
    tags = []
    seen = set()
    for item in re.split(r"[,;\n]", text(values.get("tags", ""), 500)):
        item = " ".join(unicodedata.normalize("NFC", item).split())
        key = item.casefold()
        if item and key not in seen:
            tags.append(text(item, 60))
            seen.add(key)
    labels["tags"] = text(", ".join(tags), 255)
    return labels


# How a question with several right choices is marked. Without a rule only the
# exact set earns points. The formulas are those of the basic Quiz.
MULTIPLE_RULES = {
    "partial_credit": "Từng phần, trừ theo tỉ lệ phương án sai",
    "right_minus_wrong": "Mỗi phương án sai trừ một phương án đúng",
    "correct_only": "Chỉ tính phương án đúng, không trừ sai",
}


def identifier(value):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise PaperError(
            "Mã chỉ gồm chữ, số, dấu gạch ngang và gạch dưới (tối đa 64 ký tự)."
        )
    return value


def array(value, maximum, minimum=0):
    if not isinstance(value, list) or not minimum <= len(value) <= maximum:
        raise PaperError("Số lượng mục không hợp lệ.")
    return value


def unique(items):
    if len(items) != len(set(items)):
        raise PaperError("Có mã hoặc đáp án trùng.")


def options(raw, minimum=2, maximum=24):
    items = [
        {"id": identifier(opt.get("id")), "text": text(opt.get("text"), 4000, True)}
        for opt in array(raw, maximum, minimum)
    ]
    unique([opt["id"] for opt in items])
    return items


def normalize_question(q):
    if q.get("import_issues"):
        raise PaperError(
            "Rà nội dung chuyển đổi và xác nhận đã kiểm tra trong trình soạn."
        )
    kind = q.get("kind")
    if kind not in KINDS:
        raise PaperError("Dạng câu hỏi không được hỗ trợ.")
    qid = identifier(q.get("id"))
    out = {
        "id": qid,
        "kind": kind,
        "body": text(q.get("body", ""), required=True),
        "points": str(points(q.get("points", "1"))),
        # A drawing missing from a solution must not stop the exam.
        "explanation": re.sub(
            r"\[HÌNH TIKZ [^\]]*\]",
            "[Hình trong lời giải chưa dựng]",
            text(q.get("explanation", "")),
        ),
        "fixed": q.get("fixed") is True,
        **{key: value for key, value in quiz_labels(q).items() if value},
    }
    if kind != "ES" and q.get("key") in (None, "", [], {}):
        raise PaperError("Chưa có đáp án. Thêm đáp án trước khi lưu hoặc giao bài.")
    if kind in {"MC", "MA", "TF", "TG", "MT", "OR"}:
        out["options"] = (
            [{"id": "true", "text": "Đúng"}, {"id": "false", "text": "Sai"}]
            if kind == "TF"
            else options(
                q.get("options"), 4 if kind == "TG" else 2, 4 if kind == "TG" else 24
            )
        )
    if kind in {"MC", "MA", "TF", "OR"}:
        ids = {opt["id"] for opt in out["options"]}
        key = array(q.get("key"), len(ids), 1)
        if any(not isinstance(k, str) or k not in ids for k in key):
            raise PaperError("Đáp án phải khớp mã phương án.")
        unique(key)
        if (kind in {"MC", "TF"} and len(key) != 1) or (
            kind == "OR" and set(key) != ids
        ):
            raise PaperError("Số đáp án không phù hợp với dạng câu.")
        out["key"] = key
        if kind == "MA" and q.get("rule"):
            if q["rule"] not in MULTIPLE_RULES:
                raise PaperError("Chọn lại cách chấm câu nhiều đáp án.")
            out["rule"] = q["rule"]
    elif kind == "TG":
        key = q.get("key")
        ids = {opt["id"] for opt in out["options"]}
        if (
            not isinstance(key, dict)
            or set(key) != ids
            or any(type(v) is not bool for v in key.values())
        ):
            raise PaperError("Mỗi ý cần một đáp án Đúng hoặc Sai.")
        out["key"] = key
        out["ladder"] = q.get("ladder") is not False
    elif kind == "MT":
        out["targets"] = options(q.get("targets"))
        key = q.get("key")
        ids = {item["id"] for item in out["options"]}
        targets = {item["id"] for item in out["targets"]}
        if (
            not isinstance(key, dict)
            or set(key) != ids
            or any(not isinstance(v, str) or v not in targets for v in key.values())
        ):
            raise PaperError("Mỗi mục bên trái cần một mục ghép hợp lệ.")
        out["key"] = key
    elif kind in {"SA", "FB"}:
        blanks = [
            [text(answer, 300, True) for answer in array(variants, 20, 1)]
            for variants in array(q.get("key"), 1 if kind == "SA" else 20, 1)
        ]
        out["key"] = blanks
        out["case_sensitive"] = q.get("case_sensitive") is True
        out["partial"] = q.get("partial") is not False if kind == "FB" else False
        if kind == "FB":
            markers = re.findall(r"\[\[([0-9]{1,2})\]\]", out["body"])
            if markers and sorted(int(i) for i in markers) != list(
                range(1, len(blanks) + 1)
            ):
                raise PaperError(
                    "Các ô [[1]], [[2]]… phải khớp số nhóm đáp án, mỗi ô xuất hiện một lần."
                )
    elif kind == "NU":
        out["key"] = str(number(q.get("key")))
        tolerance = number(q.get("tolerance", "0"))
        if tolerance < ZERO:
            raise PaperError("Sai số phải không âm.")
        out["tolerance"] = str(tolerance)
        places = q.get("decimals")
        if places is not None and (type(places) is not int or not 0 <= places <= 12):
            raise PaperError("Số chữ số thập phân bắt buộc phải từ 0 đến 12.")
        if places is not None and -Decimal(out["key"]).as_tuple().exponent != places:
            raise PaperError("Đáp số mẫu phải ghi đủ số chữ số thập phân đã chọn.")
        out["decimals"] = places
    elif kind == "ES" and q.get("files") is True:
        out["files"] = True
    return out


def audio_settings(raw):
    """One recording shared by a passage. Zero plays means no limit."""
    if not raw:
        return None
    if not isinstance(raw, dict) or not re.fullmatch(
        r"asset:[a-f0-9-]{36}", str(raw.get("asset", ""))
    ):
        raise PaperError("Tệp bài nghe không hợp lệ. Tải lại tệp âm thanh.")
    plays = raw.get("plays", 0)
    if type(plays) is not int or not 0 <= plays <= 20:
        raise PaperError("Số lượt nghe phải từ 0 đến 20.")
    return {"asset": raw["asset"], "plays": plays}


def normalize_paper(raw, *, allow_zero_total=False):
    if not isinstance(raw, dict):
        raise PaperError("Dữ liệu đề không hợp lệ.")
    sections = []
    all_ids = []
    total = ZERO
    for section in array(raw.get("sections"), 24, 1):
        sid = identifier(section.get("id"))
        groups = []
        for group in array(section.get("groups"), MAX_QUESTIONS, 1):
            gid = identifier(group.get("id"))
            questions = []
            for q in array(group.get("questions"), MAX_QUESTIONS, 1):
                try:
                    item = normalize_question(q)
                except (PaperError, AttributeError, TypeError) as err:
                    raise PaperError(
                        f"Phần {sid}, câu {q.get('id', '?') if isinstance(q, dict) else '?'} — {err}"
                    ) from err
                questions.append(item)
                all_ids.append(f"{sid}/{item['id']}")
                total += Decimal(item["points"])
                if len(all_ids) > MAX_QUESTIONS:
                    raise PaperError(f"Mỗi đề tối đa {MAX_QUESTIONS} câu.")
            groups.append(
                {
                    "id": gid,
                    "title": text(group.get("title", ""), 255),
                    "prompt": text(group.get("prompt", ""), 20000),
                    "fixed": group.get("fixed") is True,
                    "questions": questions,
                }
            )
            audio = audio_settings(group.get("audio"))
            if audio:
                groups[-1]["audio"] = audio
        unique([group["id"] for group in groups])
        sections.append(
            {
                "id": sid,
                "title": text(section.get("title", ""), 255, True),
                "instructions": text(section.get("instructions", ""), 6000),
                "shuffle": section.get("shuffle") is True,
                "shuffle_choices": section.get("shuffle_choices") is True,
                "groups": groups,
            }
        )
    unique([section["id"] for section in sections])
    unique(all_ids)
    if total <= ZERO and not allow_zero_total:
        raise PaperError("Đề cần có tổng điểm lớn hơn 0.")
    if raw.get("scale10") is True and total != 10:
        raise PaperError(f"Đề thang 10 hiện có tổng điểm {total}; cần đúng 10,00 điểm.")
    normalized = {"sections": sections, "scale10": raw.get("scale10") is True}
    serialized = json.dumps(normalized, ensure_ascii=False)
    if any(
        marker in serialized
        for marker in (
            "[CÔNG THỨC WORD CẦN SỬA]",
            "[ẢNH WORD CẦN SỬA]",
            "[HÌNH TIKZ ",
            "[Cần bổ sung ảnh ",
        )
    ):
        raise PaperError("Còn ảnh hoặc công thức cần sửa trước khi giao bài.")
    return normalized, len(all_ids), total


def questions(data):
    for section in data["sections"]:
        for group in section["groups"]:
            for q in group["questions"]:
                yield f"{section['id']}/{q['id']}", section["id"], q


def assets_in(data):
    # Only formatted public-facing fields may contain exam asset references.
    for section in data["sections"]:
        yield from ASSET.findall(section["instructions"])
        for group in section["groups"]:
            yield from ASSET.findall(group["prompt"])
            yield from ASSET.findall((group.get("audio") or {}).get("asset", ""))
            for q in group["questions"]:
                yield from ASSET.findall(q["body"])
                for item in chain(q.get("options", []), q.get("targets", [])):
                    yield from ASSET.findall(item["text"])


def make_layout(data, seed):
    rng = random.Random(seed)
    layout = {}
    for section in data["sections"]:
        flexible = [g["id"] for g in section["groups"] if not g["fixed"]]
        if section["shuffle"]:
            rng.shuffle(flexible)
        remaining = iter(flexible)
        grouped = [
            g["id"] if g["fixed"] else next(remaining) for g in section["groups"]
        ]
        variants = {}
        for group in section["groups"]:
            for q in group["questions"]:
                kind = q["kind"]
                ids = [opt["id"] for opt in q.get("options", [])]
                if kind == "OR" or (
                    section["shuffle_choices"]
                    and not q["fixed"]
                    and kind in {"MC", "MA"}
                ):
                    rng.shuffle(ids)
                    # A list that starts in order looks answered when it is not.
                    while kind == "OR" and ids == q.get("key"):
                        rng.shuffle(ids)
                targets = [opt["id"] for opt in q.get("targets", [])]
                if section["shuffle_choices"] and not q["fixed"] and kind == "MT":
                    rng.shuffle(targets)
                variants[q["id"]] = {"options": ids, "targets": targets}
        layout[section["id"]] = {"groups": grouped, "variants": variants}
    return layout


def as_answer(q, raw):
    kind = q["kind"]
    if raw is None:
        return None
    if kind in {"MC", "MA", "TF", "OR"}:
        choices = {v["id"] for v in q["options"]}
        raw = array(raw, 1 if kind in {"MC", "TF"} else len(choices))
        if any(not isinstance(v, str) or v not in choices for v in raw):
            raise PaperError("Phương án không thuộc câu hỏi.")
        unique(raw)
        return raw
    if kind in {"TG", "MT"}:
        ids = {v["id"] for v in q["options"]}
        targets = {v["id"] for v in q.get("targets", [])}
        if (
            not isinstance(raw, dict)
            or not set(raw) <= ids
            or any(
                (
                    (v is not None and type(v) is not bool)
                    if kind == "TG"
                    else (
                        v is not None and (not isinstance(v, str) or v not in targets)
                    )
                )
                for v in raw.values()
            )
        ):
            raise PaperError("Câu trả lời không khớp các ý trong đề.")
        return {k: v for k, v in raw.items() if v is not None}
    if kind == "FB":
        return [text(v, 400) for v in array(raw, len(q["key"]))]
    return text(raw, 12000 if kind == "ES" else 400)


def norm_text(value, sensitive):
    phrase = " ".join(unicodedata.normalize("NFC", value).split())
    plain = phrase.replace("−", "-")
    if NUMBER.fullmatch(plain):
        # 2,5 and 2.5 are the same number in a short answer, and so is 2,50
        # unless the author asked for the exact writing. 007 is not a number.
        if sensitive or re.match(r"[+-]?0[0-9]", plain):
            return plain.replace(",", ".")
        value = Decimal(plain.replace(",", ".")).normalize()
        return format(value if value else ZERO, "f")
    return phrase if sensitive else phrase.casefold()


def score(q, answer, manual=None):
    """Points for one answer. A corrected paper may accept several keys."""
    if q["kind"] != "ES":
        if q.get("free"):
            return Decimal(q["points"]).quantize(CENT)
        return max(
            _score({**q, "key": key}, answer)
            for key in [q.get("key"), *q.get("alt_keys", [])]
        )
    return _score(q, answer, manual)


def _multiple(rule, chosen, key, options):
    right, wrong = len(chosen & key), len(chosen - key)
    credit = Decimal(right) / len(key)
    if rule == "partial_credit" and wrong:
        credit -= Decimal(wrong) / (len(options) - len(key))
    elif rule == "right_minus_wrong":
        credit = Decimal(right - wrong) / len(key)
    return max(ZERO, credit)


def _score(q, answer, manual=None):
    kind = q["kind"]
    maximum = Decimal(q["points"])
    key = q.get("key")
    fraction = ZERO
    if kind == "ES":
        return manual if manual is not None else (None if answer else ZERO)
    if kind == "MA" and q.get("rule"):
        fraction = _multiple(q["rule"], set(answer or []), set(key), q["options"])
    elif kind in {"MC", "MA", "TF"}:
        fraction = Decimal(set(answer or []) == set(key))
    elif kind == "OR":
        fraction = Decimal(answer == key)
    elif kind in {"TG", "MT"}:
        correct = sum(
            (answer or {}).get(item) == expected for item, expected in key.items()
        )
        fraction = (
            LADDER[correct]
            if kind == "TG" and q["ladder"]
            else Decimal(correct) / len(key)
        )
    elif kind in {"SA", "FB"}:
        given = [answer] if kind == "SA" else (answer or [])
        exact = norm_text
        correct = sum(
            bool(value)
            and exact(value, q["case_sensitive"])
            in {exact(expected, q["case_sensitive"]) for expected in variants}
            for value, variants in zip(given, key)
            if value is not None
        )
        fraction = (
            Decimal(correct) / len(key)
            if q["partial"]
            else Decimal(correct == len(key))
        )
    elif kind == "NU" and answer:
        try:
            value = number(answer)
            proper_places = (
                q["decimals"] is None or -value.as_tuple().exponent == q["decimals"]
            )
            fraction = Decimal(
                proper_places and abs(value - Decimal(key)) <= Decimal(q["tolerance"])
            )
        except (PaperError, InvalidOperation):
            pass
    return (maximum * fraction).quantize(CENT)
