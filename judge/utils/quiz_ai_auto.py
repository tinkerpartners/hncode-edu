"""Automatic draft edits with server-owned snapshots and a durable audit trail.

One queued operation per question keeps the existing Celery time limits. The
browser orchestrates the whole paper, while every committed edit survives reload.
"""

import hashlib
import json
import re
from copy import deepcopy
from decimal import Decimal

from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from judge.models import Quiz, QuizPaperAsset, QuizPaperDraft
from judge.utils import quiz_ai
from judge.utils.quiz_paper import (
    KINDS,
    PaperError,
    normalize_paper,
    normalize_question,
)

PREPARE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["kind", "key_json", "labels", "reason", "confidence", "issues"],
    "properties": {
        "kind": {"type": "string", "enum": list(KINDS)},
        "key_json": {"type": "string"},
        "labels": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "issues": quiz_ai.ISSUES,
    },
}
PREPARE = quiz_ai.GUARD + """
Bạn hoàn thiện bản nháp Quiz để giáo viên xem lại TOÀN ĐỀ sau, không duyệt từng câu.
Giữ nguyên đề, dữ kiện, phương án, hình và điểm. Chỉ cấu trúc đáp án cho đúng.
Đọc cả lời giải/đáp án sẵn có nhưng phải tự kiểm tra vì nguồn có thể sai.
Không suy đoán dữ kiện thiếu, không sửa số liệu để khớp lời giải. Câu mâu thuẫn
hoặc không đủ căn cứ: confidence low và issues error, không bịa đáp án.
key_json là MỘT CHUỖI chứa JSON đúng cấu trúc key HNCode:
MC/MA/TF/OR: mảng mã phương án THẬT từ câu (TF: ["true"] hoặc ["false"]);
TG: object mã ý -> boolean; MT: object mã trái -> mã phải;
SA: mảng chứa một mảng các đáp án tương đương, ví dụ [["Hà Nội","Hanoi"]];
NU: chuỗi số, giữ số chữ số thập phân yêu cầu; FB: mảng các mảng đáp án theo ô.
ES: null, không biến tự luận thành câu chấm máy.
Giữ nguyên kind. Ngoại lệ DUY NHẤT: SA/NU có nhiều ý/đáp số độc lập -> FB.
Với ngoại lệ đó, labels mô tả rõ TỪNG ô cần trả lời theo đúng thứ tự và ngữ nghĩa
của đề; ví dụ '(b) Giờ tới ga Táo (HH:MM)'. Tách các đáp số độc lập, không nhét
chuỗi nhiều đáp số vào một ô. Mỗi label khớp một nhóm key; tối đa 20 ô.
Nếu câu đã là FB và đã có [[1]], [[2]] thì giữ nguyên các ô, labels để rỗng.
Máy chủ sẽ GIỮ NGUYÊN toàn bộ đề gốc và thêm các ô trả lời cuối câu, nên không
trả lại hay viết lại đề. Các dạng còn lại labels phải rỗng.
Chỉ thêm biến thể đáp án nếu chắc chắn tương đương. Không tự đổi đơn vị.
reason: giải thích ngắn các sửa đổi. Không đưa chỉ dẫn vào dữ liệu đáp án.
"""

PREPARE += """
Nếu key thiếu/rỗng, bạn PHẢI tự giải từ đề và ngữ liệu được cung cấp để đề xuất
key_json; không coi thiếu đáp án nguồn là thiếu dữ kiện giải bài. Sau khi giải,
kiểm lại độc lập và chỉ confidence high khi đủ căn cứ. Nếu không giải được,
giữ nguyên cấu trúc, confidence low, nêu rõ dữ kiện còn thiếu trong issues.
Đáp án nguồn và lời giải có sẵn chỉ là tham khảo, không phải bằng chứng đúng.
Ánh xạ đúng mã phương án thật (không dùng chữ A/B nếu mã thật là x/y). Với câu
phủ định, chọn nhiều, đúng/sai theo cụm, ghép cặp hay sắp xếp: đọc đủ mọi ý.
Phân số, dấu âm, đơn vị và độ chính xác phải đúng yêu cầu gốc. Không thêm biến
thể làm lỏng tiêu chí chấm. Với bài nghe thiếu audio/transcript hoặc hình không
đọc được, không dùng kiến thức chung để đoán. reason nêu căn cứ ngắn gọn cho
đáp án và phép kiểm lại; không chỉ viết 'đã sửa'. reason viết cho giáo viên đọc:
gọi phương án bằng chữ cái in hoa theo vị trí (A, B, C...), không nhắc 'key' hay mã.
Đáp án nguồn sai không phải là lỗi của đề: sửa trong key_json và nêu ở reason,
KHÔNG đưa vào issues. issues chỉ dành cho đề thiếu dữ kiện, mâu thuẫn, mơ hồ.
Lời thoại “Listen!” trong câu ngữ pháp/từ vựng không tự biến câu đó thành bài nghe.
Chỉ yêu cầu âm thanh nếu thông tin để trả lời nằm trong âm thanh chưa cung cấp.
"""


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def entries(data):
    for s in data["sections"]:
        for g in s["groups"]:
            for q in g["questions"]:
                yield f"{s['id']}/{q['id']}", s, g, q


def content_digest(data):
    cleaned = {
        "sections": deepcopy(data["sections"]),
        "scale10": data.get("scale10") is True,
    }
    for _, _, _, q in entries(cleaned):
        q.pop("ai", None)
        q.pop("ai_auto", None)
        q.pop("review", None)
    for name in ("_ai_review", "_ai_run"):
        cleaned.pop(name, None)
    return digest(cleaned)


def _record(user, quiz, event):
    LogEntry.objects.create(
        user_id=user.pk,
        content_type=ContentType.objects.get_for_model(Quiz),
        object_id=str(quiz.pk),
        object_repr=quiz.title[:200],
        action_flag=CHANGE,
        change_message=json.dumps(
            [
                {"changed": {"fields": ["Quiz AI: " + event["action"]]}},
                {"quiz_ai": event},
            ],
            ensure_ascii=False,
        ),
    )


def history(quiz, limit=100, before=None):
    logs = (
        LogEntry.objects.filter(
            content_type=ContentType.objects.get_for_model(Quiz),
            object_id=str(quiz.pk),
            change_message__contains='"quiz_ai"',
        )
        .select_related("user")
        .order_by("-pk")
    )
    if before:
        logs = logs.filter(pk__lt=before)
    result = []
    for log in logs[:limit]:
        for item in json.loads(log.change_message):
            if "quiz_ai" in item:
                result.append(
                    {
                        "id": log.pk,
                        "at": log.action_time.isoformat(),
                        "user": log.user.username,
                        **item["quiz_ai"],
                    }
                )
    return result


def _shaped(kind, key):
    """Accept the same answer in a slightly different JSON shape."""
    if kind in {"MC", "TF"} and isinstance(key, (str, bool)):
        return [str(key).lower() if isinstance(key, bool) else key]
    if kind == "NU" and isinstance(key, list) and len(key) == 1:
        key = key[0]
    if kind == "NU" and type(key) in {int, float}:
        return str(key)
    if kind == "SA" and isinstance(key, str):
        return [[key]]
    if kind == "SA" and isinstance(key, list) and key:
        return [key] if all(isinstance(v, str) for v in key) else key
    if kind == "FB" and isinstance(key, list):
        return [[v] if isinstance(v, str) else v for v in key]
    return key


def _candidate(raw, prepared):
    if prepared["confidence"] != "high" or any(
        i["severity"] == "error" for i in prepared["issues"]
    ):
        raise PaperError("AI chưa đủ căn cứ để tự chỉnh câu này.")
    q = deepcopy(raw)
    q.pop("import_issues", None)
    q.pop("ai", None)
    q.pop("review", None)
    try:
        key = json.loads(prepared["key_json"])
    except (ValueError, TypeError) as error:
        key = str(prepared["key_json"]).strip()
        # A bare word is a short answer whose quotes were left out.
        if prepared["kind"] != "SA" or not key or re.search(r'[\[\]{}"\n]', key):
            raise PaperError("AI trả đáp án chưa đúng định dạng.") from error
    q["key"] = _shaped(prepared["kind"], key)
    if prepared["kind"] != raw["kind"]:
        if raw["kind"] not in {"SA", "NU"} or prepared["kind"] != "FB":
            raise PaperError("AI định đổi dạng câu ngoài phạm vi cho phép.")
        labels = prepared["labels"]
        if (
            not isinstance(q["key"], list)
            or not 2 <= len(labels) == len(q["key"]) <= 20
            or any(
                not label.strip() or len(label) > 180 or re_unsafe(label)
                for label in labels
            )
        ):
            raise PaperError("Chưa khớp các ô trả lời của câu nhiều ý.")
        q["kind"] = "FB"
        q["body"] = (
            raw["body"]
            + "\n\n**Trả lời từng ý:**\n"
            + "\n".join(
                f"- {label.strip()}: [[{i}]]" for i, label in enumerate(labels, 1)
            )
        )
        q["partial"] = True
    elif prepared["labels"] and raw["kind"] != "FB":
        raise PaperError("AI thêm ô trả lời ngoài phạm vi câu.")
    normalized = normalize_question(q)
    # Only the key and an explicitly allowed multi-answer layout can change.
    for field in ("kind", "body", "key", "partial"):
        if field in normalized:
            q[field] = normalized[field]
    return q


def re_unsafe(label):
    return any(x in label for x in ("\n", "\r", "[[", "]]", "<", ">", "!["))


def _check_first(raw, prompt, load, audio_missing):
    """Solve a question that already has a key; stop when the key holds.

    Returns (question, result), or (None, cost) when the layout itself has to be
    prepared: several answers behind one box, or a key the server cannot read.
    """
    if raw["kind"] != "ES" and (
        raw.get("key") in (None, "", [], {}) or quiz_ai._local_issues(raw)
    ):
        return None, Decimal(0)
    try:
        normalize_question({k: v for k, v in raw.items() if k != "import_issues"})
    except (PaperError, TypeError, AttributeError, ValueError):
        return None, Decimal(0)
    checked = quiz_ai.review(raw, prompt, load, audio_missing=audio_missing)
    key = checked.pop("proposal_key", None)
    if key is None:
        several = raw["kind"] in {"SA", "NU"} and any(
            i["severity"] == "error" and i["field"] == "answer"
            for i in checked["issues"]
        )
        return (None, Decimal(checked["cost"])) if several else (raw, checked)
    q = {**deepcopy(raw), "key": key}
    checked["verdict"] = "agree"
    checked["preparation"] = (
        f"Đáp án cũ: {quiz_ai.key_label(raw)}. Đáp án mới: {quiz_ai.key_label(q)}. "
        "Hai lượt giải độc lập cùng ra đáp án mới."
    )
    return q, checked


def prepare(raw, prompt, load, *, audio_missing=False):
    done, spent = _check_first(raw, prompt, load, audio_missing)
    if done is not None:
        return done, spent
    q, result = _prepare(raw, prompt, load, audio_missing=audio_missing)
    result["cost"] = str(spent + Decimal(result["cost"]))
    return q, result


def _prepare(raw, prompt, load, *, audio_missing=False):
    content = quiz_ai.Content(load)
    # Only display fields may carry assets. Internal source metadata isn't sent.
    shown = {
        k: raw.get(k)
        for k in (
            "id",
            "kind",
            "body",
            "options",
            "targets",
            "key",
            "explanation",
            "points",
            "decimals",
            "tolerance",
        )
    }
    for field in ("body", "explanation"):
        shown[field] = content.text(shown[field])
    for field in ("options", "targets"):
        shown[field] = [
            {**o, "text": content.text(o["text"])} for o in shown[field] or []
        ]
    context = content.text(prompt)
    if content.missing or audio_missing:
        return raw, {
            "verdict": "unclear",
            "issues": [],
            "reasoning": "Thiếu hình hoặc âm thanh để tự chỉnh. Nội dung gốc được giữ nguyên.",
            "cost": "0",
            "model": "",
        }
    prepared, cost = quiz_ai.ask(
        "quiz_auto_prepare",
        PREPARE,
        content.message(
            "<de>\n"
            + json.dumps({"context": context, "question": shown}, ensure_ascii=False)
            + "\n</de>"
        ),
        PREPARE_SCHEMA,
    )
    try:
        q = _candidate(raw, prepared)
    except PaperError as error:
        return raw, {
            "verdict": "unclear",
            "issues": quiz_ai._issues(prepared["issues"]),
            "reasoning": str(error) + " " + prepared["reason"],
            "cost": str(cost),
            "model": quiz_ai._models()[0],
        }
    # The checker solves independently. Source notes remain separate evidence.
    # For an appended multi-part layout, use the original source explanation
    # only in the second review pass, just as for every existing question.
    checked = quiz_ai.review(q, prompt, load, audio_missing=audio_missing)
    checked["cost"] = str(cost + Decimal(checked["cost"]))
    checked["preparation"] = prepared["reason"]
    if checked["verdict"] not in {"agree", "key_ok", "none"} or any(
        i["severity"] == "error" for i in checked["issues"]
    ):
        return raw, checked
    # An imported source warning isn't erased merely because a key was solved.
    # Source/format issues remain visible in the whole-paper review, with no
    # per-question acceptance requirement. Final confirmation handles them.
    if raw.get("import_issues"):
        q["import_issues"] = raw["import_issues"]
    return q, checked


def _same_run(draft, run, revision):
    """Whether every save since this revision came from the same AI run."""
    last = draft.data.get("_ai_run")
    return bool(
        run
        and isinstance(last, dict)
        and last.get("id") == run
        and last.get("to") == draft.revision
        and last.get("from", draft.revision) <= revision <= draft.revision
    )


def _stamp(locked, run, since):
    """Count one more save; questions of one run may then finish in any order."""
    if _same_run(locked, run, since):
        since = min(since, locked.data["_ai_run"]["from"])
    locked.revision += 1
    if run:
        locked.data["_ai_run"] = {"id": run, "from": since, "to": locked.revision}


def _locked_question(quiz, ref, fingerprint, run, revision):
    """The question as saved now, only if nobody else edited the paper."""
    locked = QuizPaperDraft.objects.select_for_update().get(quiz=quiz)
    found = next((x for x in entries(locked.data) if x[0] == ref), None)
    if (
        locked.revision != revision
        and not _same_run(locked, run, revision)
        or found is None
        or question_digest(found[3], found[1], found[2]) != fingerprint
    ):
        raise PaperError(
            "Đề vừa thay đổi trong lúc AI chạy. Không ghi đè nội dung mới."
        )
    return locked, found[3]


def process(request, quiz, data):
    """Read the authoritative draft, compute outside the lock, CAS the edit+log."""
    revision, ref = data.get("revision"), data.get("ref")
    run = str(data.get("run") or "")[:64]
    draft = QuizPaperDraft.objects.get(quiz=quiz)
    if type(revision) is not int or (
        revision != draft.revision and not _same_run(draft, run, revision)
    ):
        raise PaperError("Bản nháp đã thay đổi. Tải lại trước khi tiếp tục AI.")
    found = next((x for x in entries(draft.data) if x[0] == ref), None)
    if found is None:
        raise PaperError("Không còn câu này trong bản nháp.")
    _, section, group, raw = found
    revision = draft.revision
    before = deepcopy(raw)
    fingerprint = question_digest(raw, section, group)
    if raw.get("ai_auto", {}).get("fingerprint") == fingerprint and not data.get(
        "force"
    ):
        # A renderer checksum upgrade doesn't require another paid solve. JSONB
        # may reorder object keys; refresh only this display metadata atomically.
        expected_face = client_face(raw, section, group)
        if raw["ai_auto"].get("face") != expected_face:
            with transaction.atomic():
                locked, current = _locked_question(
                    quiz, ref, fingerprint, run, revision
                )
                current["ai_auto"]["face"] = expected_face
                _stamp(locked, run, revision)
                locked.save(update_fields=["data", "revision"])
                return {
                    "revision": locked.revision,
                    "question": current,
                    "skipped": True,
                }
        return {"revision": revision, "question": raw, "skipped": True}

    def load(token):
        asset = QuizPaperAsset.objects.filter(
            quiz=quiz, token=token, mime__startswith="image/"
        ).first()
        return bytes(asset.content) if asset else None

    prompt = "\n\n".join(
        str(v) for v in (section.get("instructions"), group.get("prompt")) if v
    )
    try:
        candidate, result = prepare(
            raw, prompt, load, audio_missing=bool(group.get("audio"))
        )
    except PaperError as error:
        candidate, result = raw, {
            "verdict": "unclear",
            "issues": [],
            "reasoning": str(error),
            "model": "",
            "cost": None,
            "error": True,
        }
    candidate = deepcopy(candidate)
    candidate.pop("ai_auto", None)
    candidate.pop("ai", None)
    candidate.pop("review", None)
    changed = {
        field: {"before": before.get(field), "after": candidate.get(field)}
        for field in ("kind", "body", "key", "partial", "explanation")
        if before.get(field) != candidate.get(field)
    }
    candidate["ai_auto"] = {
        "at": timezone.now().isoformat(),
        "result": result,
        "changed": list(changed),
    }
    result["prepare_model"] = quiz_ai._models()[0]
    candidate["ai_auto"]["fingerprint"] = (
        "" if result.get("error") else question_digest(candidate, section, group)
    )
    candidate["ai_auto"]["face"] = client_face(candidate, section, group)
    with transaction.atomic():
        locked, current = _locked_question(quiz, ref, fingerprint, run, revision)
        current.clear()
        current.update(candidate)
        locked.data.pop("_ai_review", None)
        _stamp(locked, run, revision)
        locked.save(update_fields=["data", "revision"])
        _record(
            request.user,
            quiz,
            {
                "action": "auto",
                "ref": ref,
                "run": run,
                "revision": locked.revision,
                "changed": changed,
                "before": before,
                "after": candidate,
                "result": result,
            },
        )
    return {
        "revision": locked.revision,
        "question": candidate,
        "changed": list(changed),
        "result": result,
    }


def question_digest(q, section, group):
    clean = {k: v for k, v in q.items() if k not in {"ai_auto", "ai", "review"}}
    return digest(
        [
            quiz_ai.PROMPT_VERSION,
            quiz_ai._models(),
            clean,
            section.get("instructions"),
            group.get("prompt"),
            group.get("audio"),
        ]
    )


def client_face(q, section, group):
    def stable(value):
        if isinstance(value, dict):
            return [[key, stable(value[key])] for key in sorted(value)]
        if isinstance(value, list):
            return [stable(item) for item in value]
        return value

    values = [
        q.get(k)
        for k in (
            "kind",
            "body",
            "options",
            "targets",
            "key",
            "explanation",
            "tolerance",
            "import_issues",
            "points",
            "decimals",
            "case_sensitive",
            "partial",
        )
    ]
    values.append(
        [section.get("instructions"), group.get("prompt"), group.get("audio")]
    )
    encoded = json.dumps(
        stable(values), ensure_ascii=False, separators=(",", ":")
    ).encode("utf-16-le")
    value = 2166136261
    for at in range(0, len(encoded), 2):
        value = (
            (value ^ int.from_bytes(encoded[at : at + 2], "little")) * 16777619
        ) & 0xFFFFFFFF
    return f"{value:x}:{len(encoded)//2}"


def finalize(request, quiz, revision):
    """One teacher confirmation of the complete draft, never publication."""
    with transaction.atomic():
        draft = QuizPaperDraft.objects.select_for_update().get(quiz=quiz)
        if type(revision) is not int or revision != draft.revision:
            raise PaperError("Bản nháp đã thay đổi. Xem lại đề trước khi xác nhận.")
        candidate = deepcopy(draft.data)
        candidate.pop("_ai_run", None)
        source_issues = []
        for ref, section, group, q in entries(candidate):
            if q.get("import_issues"):
                previous_valid = q.get("ai_auto", {}).get("face") == client_face(
                    q, section, group
                )
                source_issues.append({"ref": ref, "issues": q.pop("import_issues")})
                if previous_valid:
                    q["ai_auto"]["face"] = client_face(q, section, group)
                    if not q["ai_auto"]["result"].get("error"):
                        q["ai_auto"]["fingerprint"] = question_digest(q, section, group)
        normalize_paper(candidate)
        candidate["_ai_review"] = {
            "at": timezone.now().isoformat(),
            "user": request.user.username,
            "fingerprint": content_digest(candidate),
        }
        draft.data = candidate
        draft.revision += 1
        draft.save(update_fields=["data", "revision"])
        _record(
            request.user,
            quiz,
            {
                "action": "whole_review",
                "revision": draft.revision,
                "source_issues_acknowledged": source_issues,
                "fingerprint": candidate["_ai_review"]["fingerprint"],
            },
        )
    return {"revision": draft.revision, "paper": candidate}
