"""Configure existing Quiz deliveries while preserving attempts and source slots."""

from django.core.exceptions import ValidationError

from judge.models import QuizAttempt, QuizPaperDelivery
from judge.utils.quiz_paper import PaperError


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
            "Nơi giao này đã có lượt làm. Giữ phiên bản và cấu hình đã cấp. "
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
        defaults={"version": version, "time_limit": time_limit, **(rules or {})}
    )
    return delivery
