"""Configure existing Quiz deliveries while preserving attempts and source slots."""

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils.html import format_html, format_html_join

from judge.models import QuizAttempt, QuizPaperDelivery
from judge.utils.quiz_paper import PaperError, questions


def configure_delivery(
    quiz, version, relation, slot, time_limit=0, settings=None, rules=None
):
    """The caller locks the Quiz and the Lesson/Contest in its transaction."""
    settings = settings or {}
    lookup = {relation: slot}
    delivery = QuizPaperDelivery.objects.select_for_update().filter(**lookup).first()
    changed = (
        delivery is None
        or delivery.version_id != version.pk
        or delivery.time_limit != time_limit
    )
    changed |= any(getattr(slot, field) != value for field, value in settings.items())
    if delivery is not None:
        changed |= any(
            getattr(delivery, field) != value for field, value in (rules or {}).items()
        )
    attempts = QuizAttempt.objects.filter(quiz=quiz)
    if relation == "lesson":
        attempts = attempts.filter(lesson_quiz=slot)
    elif relation == "contest":
        attempts = attempts.filter(contest_participation__contest_id=slot.contest_id)
    else:
        attempts = attempts.filter(
            lesson_quiz__isnull=True, contest_participation__isnull=True
        )
    if changed and attempts.exists():
        raise PaperError(
            "Nơi giao này đã có lượt làm. Giữ bản đề và cấu hình đã cấp. "
            "Mở Sửa lần giao để đổi giờ, lượt và mức xem lại."
        )
    updated_fields = []
    for field, value in settings.items():
        if getattr(slot, field) != value:
            setattr(slot, field, value)
            updated_fields.append(field)
    if updated_fields:
        try:
            slot.full_clean()
        except ValidationError as error:
            raise PaperError(" ".join(error.messages)) from error
        slot.save(update_fields=updated_fields)
    delivery, _ = QuizPaperDelivery.objects.update_or_create(
        **lookup,
        defaults={"version": version, "time_limit": time_limit, **(rules or {})},
    )
    return delivery


def copy_delivery(source, relation, slot):
    """Give a cloned Lesson/Contest slot the paper version and rules of its source.

    Dates belong to the class that already took the paper, so they stay behind.
    A review promised "from a date" then waits until the teacher sets a new one,
    instead of opening at once on a date that has passed. Extensions are people,
    never copied. Returns the copy when a date was left out, else None.
    """
    copy, _ = QuizPaperDelivery.objects.update_or_create(
        **{relation: slot},
        defaults={
            "version_id": source.version_id,
            "time_limit": source.time_limit,
            "review_what": source.review_what,
            "review_when": source.review_when,
            "open_at": None,
            "close_at": None,
            "review_at": None,
        },
    )
    return copy if source.open_at or source.close_at or source.review_at else None


def copied_dates_notice(copies):
    """Links to where each copy is set: whoever clones may not own the paper."""
    return format_html(
        "Bản sao không giữ giờ mở, giờ đóng và ngày cho xem lại cũ. "
        "Đặt lại cho: {}.",
        format_html_join(
            ", ",
            '<a href="{}">{}</a>',
            (
                (
                    reverse(
                        "paper_delivery_rules", args=[copy.version.quiz.code, copy.pk]
                    ),
                    copy.version.quiz.title,
                )
                for copy in copies
            ),
        ),
    )


STRICT_FILES_NOTICE = (
    "Kỳ thi nghiêm ngặt không nhận ảnh bài làm. Câu tự luận chỉ nhận bài gõ vào "
    "ô trả lời."
)


def strict_without_files(contest):
    """Whether a paper here asks for photos the strict mode will not take."""
    return contest.is_strict and any(
        q.get("files")
        for delivery in QuizPaperDelivery.objects.filter(
            contest__contest=contest
        ).select_related("version")
        for _, _, q in questions(delivery.version.data)
    )
