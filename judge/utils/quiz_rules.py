"""When a delivery is open, how long one person has, and what they may review."""

from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from judge.models import QuizAttempt, QuizPaperExtension, QuizPaperSession
from judge.utils.quiz_paper import PaperError

REVIEW_WHAT = {
    "score": "Chỉ điểm tổng",
    "marks": "Điểm từng câu",
    "answers": "Đáp án và lời giải",
}
REVIEW_WHEN = {
    "submit": "Ngay sau khi nộp",
    "last": "Khi hết lượt hoặc đề đã đóng",
    "date": "Từ thời điểm",
}


def review_summary(version, delivery=None, participation=None):
    """Explain policy without revealing keys or answers before a student starts."""
    what = delivery.review_what if delivery else ""
    if not what:
        review = version.data.get("review", {})
        what = (
            "answers"
            if review.get("answers")
            else "marks" if review.get("correctness") else "score"
        )
    level = REVIEW_WHAT[what]
    if participation:
        timing = "Sau khi kỳ thi của bạn kết thúc và kết quả được công bố"
    elif delivery and delivery.lesson_id and delivery.lesson.is_result_hidden:
        timing = "Kết quả đang ẩn; chờ giáo viên công bố"
    elif what == "score":
        timing = "Sau khi bài được chấm xong"
    elif delivery and delivery.review_what and delivery.review_when == "date":
        timing = (
            f"Từ {timezone.localtime(delivery.review_at):%H:%M %d/%m/%Y}"
            if delivery.review_at
            else "Theo thời điểm giáo viên công bố"
        )
    elif delivery and delivery.review_what and delivery.review_when == "last":
        timing = "Khi hết lượt làm hoặc đề đã đóng, kể cả gia hạn của lớp"
    else:
        timing = "Sau khi nộp; tự luận cần chờ giáo viên chấm"
    return {"level": level, "timing": timing}


def whole(value, low, high, label):
    try:
        number = int(str(value).strip())
    except ValueError as error:
        raise PaperError(f"{label} phải là số nguyên.") from error
    if not low <= number <= high:
        raise PaperError(f"{label} phải từ {low} đến {high}.")
    return number


def moment(value, label):
    """A date and time typed in the teacher's own time zone."""
    value = str(value or "").strip()
    if not value:
        return None
    try:
        found = parse_datetime(value)
    except ValueError:
        found = None
    if not isinstance(found, datetime) or not 2000 <= found.year <= 2200:
        raise PaperError(f"{label} không hợp lệ.")
    return timezone.make_aware(found) if timezone.is_naive(found) else found


def read_rules(post, timed=True):
    """Validated delivery fields from a form. Contests keep their own clock."""
    rules = {}
    if timed:
        rules["open_at"] = moment(post.get("open_at"), "Giờ mở")
        rules["close_at"] = moment(post.get("close_at"), "Giờ đóng")
        if (
            rules["open_at"]
            and rules["close_at"]
            and rules["close_at"] <= rules["open_at"]
        ):
            raise PaperError("Giờ đóng phải sau giờ mở.")
    what, when = post.get("review_what", ""), post.get("review_when", "submit")
    if what not in {"", *REVIEW_WHAT} or when not in REVIEW_WHEN:
        raise PaperError("Chọn mức xem lại hợp lệ.")
    if not timed and when == "last":
        when = "submit"
    at = moment(post.get("review_at"), "Thời điểm xem lại") if when == "date" else None
    if when == "date" and at is None:
        raise PaperError("Nhập thời điểm cho xem lại.")
    return {**rules, "review_what": what, "review_when": when, "review_at": at}


def extension_for(delivery, profile):
    if delivery is None or profile is None:
        return None
    return QuizPaperExtension.objects.filter(delivery=delivery, user=profile).first()


def closing(delivery, extension):
    times = [delivery.close_at]
    if extension and extension.close_at:
        times.append(extension.close_at)
    return max(times) if all(times) else None


def attempt_limit(delivery, extension):
    """Zero means no limit."""
    if not delivery or not delivery.lesson_id or not delivery.lesson.max_attempts:
        return 0
    return delivery.lesson.max_attempts + (extension.attempts if extension else 0)


def settled_lesson_quizzes(profile, slots):
    """Ids of the CourseLessonQuiz rows this student can do nothing more about.

    No attempt is in progress, and the attempts are used up or the paper has
    closed for this student. The score plays no part, so using this tells nothing
    about a hidden one. Load the slots with their paper_delivery.
    """
    slots = list(slots)
    if not slots:
        return set()
    attempts = {
        row["lesson_quiz_id"]: row
        for row in QuizAttempt.objects.filter(
            user=profile, lesson_quiz__in=slots, contest_participation__isnull=True
        )
        .order_by()
        .values("lesson_quiz_id")
        .annotate(used=Count("id"), working=Count("id", filter=Q(is_submitted=False)))
    }
    deliveries = {
        slot.pk: delivery
        for slot in slots
        if (delivery := getattr(slot, "paper_delivery", None))
    }
    extensions = (
        {
            extension.delivery_id: extension
            for extension in QuizPaperExtension.objects.filter(
                delivery__in=deliveries.values(), user=profile
            )
        }
        if deliveries
        else {}
    )
    now = timezone.now()
    settled = set()
    for slot in slots:
        row = attempts.get(slot.pk, {"used": 0, "working": 0})
        if row["working"]:
            continue
        delivery = deliveries.get(slot.pk)
        limit, close = slot.max_attempts, None
        if delivery:
            extension = extensions.get(delivery.pk)
            limit = attempt_limit(delivery, extension)
            close = closing(delivery, extension)
        if (limit and row["used"] >= limit) or (close and now >= close):
            settled.add(slot.pk)
    return settled


def deadline_for(delivery, extension, start, minutes=None):
    """The moment an attempt ends outside a contest, or None."""
    minutes = delivery.time_limit if minutes is None else minutes
    times = []
    if minutes:
        extra = extension.minutes if extension else 0
        times.append(start + timedelta(minutes=minutes + extra))
    close = closing(delivery, extension)
    if close:
        times.append(close)
    return min(times) if times else None


def check_open(delivery, extension, now):
    if delivery.open_at and now < delivery.open_at:
        local = timezone.localtime(delivery.open_at)
        raise PaperError(f"Đề mở lúc {local:%H:%M %d/%m/%Y}.")
    close = closing(delivery, extension)
    if close and now >= close:
        raise PaperError("Đề đã đóng.")


def refresh_open_sessions(delivery, old_minutes, preserve_deadlines=False, users=None):
    """Move the end of attempts in progress. A shorter limit never cuts them.

    With `users`, only the attempts of these profiles are looked at.
    """
    if delivery.contest_id:
        return 0
    now = timezone.now()
    minutes = (
        max(old_minutes, delivery.time_limit)
        if old_minutes and delivery.time_limit
        else 0
    )
    extensions = delivery.extensions.all()
    sessions = QuizPaperSession.objects.filter(
        delivery=delivery, finished_at__isnull=True
    )
    if users is not None:
        extensions = extensions.filter(user_id__in=users)
        sessions = sessions.filter(attempt__user_id__in=users)
    extensions = {e.user_id: e for e in extensions}
    moved = 0
    for session in (
        sessions.select_for_update()
        .select_related("attempt")
        .defer("answers", "layout", "results")
        .order_by("pk")
    ):
        if session.deadline and session.deadline <= now:
            continue
        end = deadline_for(
            delivery,
            extensions.get(session.attempt.user_id),
            session.attempt.start_time,
            minutes,
        )
        if preserve_deadlines and session.deadline and end and end < session.deadline:
            end = session.deadline
        if end != session.deadline:
            session.deadline = end
            session.save(update_fields=["deadline", "updated_at"])
            moved += 1
    return moved


def refresh_contest_sessions(contest):
    """Follow a contest whose end or time limit changed while papers are open."""
    open_sessions = QuizPaperSession.objects.filter(finished_at__isnull=True)
    moved = []
    with transaction.atomic():
        found = list(
            open_sessions.filter(
                attempt__contest_participation__contest=contest
            ).values_list("pk", flat=True)
        )
        # Lock the answer rows alone, as saving an answer does.
        for session in (
            open_sessions.filter(pk__in=found)
            .select_for_update()
            .prefetch_related("attempt__contest_participation__contest", "delivery")
            .defer("answers", "layout", "results")
            .order_by("pk")
        ):
            end = session.attempt.contest_participation.end_time
            if session.delivery and session.delivery.time_limit:
                end = min(
                    end,
                    session.attempt.start_time
                    + timedelta(minutes=session.delivery.time_limit),
                )
            if end != session.deadline:
                session.deadline = end
                moved.append(session)
        QuizPaperSession.objects.bulk_update(moved, ["deadline"], batch_size=500)
    return len(moved)


def review_rights(session, now=None):
    """(marks per question, answers and solutions) this student may see now."""
    now = now or timezone.now()
    delivery = session.delivery
    what = delivery.review_what if delivery else ""
    if what:
        marks, answers = what in {"marks", "answers"}, what == "answers"
    else:
        review = session.version.data.get("review", {})
        marks, answers = bool(review.get("correctness")), bool(review.get("answers"))
    if not (marks or answers) or not what:
        return marks, answers
    attempt = session.attempt
    if delivery.review_when == "date":
        allowed = bool(delivery.review_at and now >= delivery.review_at)
    elif delivery.review_when == "last" and not attempt.contest_participation_id:
        allowed = _no_more_attempts(delivery, attempt, now)
    else:
        allowed = True
    return (marks, answers) if allowed else (False, False)


def _no_more_attempts(delivery, attempt, now):
    # Late classmates with an extension must not find the answers online.
    ends = [delivery.close_at] + [
        e.close_at for e in delivery.extensions.all() if e.close_at
    ]
    if delivery.close_at and now >= max(ends):
        return True
    limit = attempt_limit(delivery, extension_for(delivery, attempt.user))
    if not limit:
        return False
    done = QuizAttempt.objects.filter(
        quiz_id=attempt.quiz_id,
        user_id=attempt.user_id,
        lesson_quiz_id=attempt.lesson_quiz_id,
        contest_participation__isnull=True,
    )
    return done.count() >= limit and not done.filter(is_submitted=False).exists()


def review_notice(session, now=None):
    """Why the review is not open yet, for the result page."""
    delivery = session.delivery
    if not delivery or delivery.review_what not in {"marks", "answers"}:
        return ""
    if any(review_rights(session, now)):
        return ""
    if delivery.review_when == "date" and delivery.review_at:
        local = timezone.localtime(delivery.review_at)
        return f"Xem lại bài từ {local:%H:%M %d/%m/%Y}."
    if delivery.review_when == "date":
        return "Giáo viên chưa đặt ngày cho xem lại bài."
    return "Xem lại bài khi đã hết lượt hoặc đề đã đóng."
