from decimal import Decimal, InvalidOperation
from uuid import uuid4

from django.db import models
from django.db.models import Q


def draft_size(data):
    """Questions and points of a draft that may still be incomplete."""
    count, total = 0, Decimal(0)
    sections = data.get("sections") if isinstance(data, dict) else None
    for section in sections if isinstance(sections, list) else ():
        for group in section.get("groups") or ():
            for question in group.get("questions") or ():
                count += 1
                try:
                    value = Decimal(str(question.get("points", "1")).replace(",", "."))
                except InvalidOperation:
                    continue
                if value.is_finite() and 0 <= value <= 1000:
                    total += value
    return count, total.quantize(Decimal("0.01"))


class QuizPaperDraft(models.Model):
    quiz = models.OneToOneField(
        "Quiz", on_delete=models.CASCADE, related_name="paper_draft"
    )
    data = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=0)
    # Shown in the library without reading every draft.
    question_count = models.PositiveIntegerField(default=0, db_default=0)
    total = models.DecimalField(
        max_digits=10, decimal_places=2, default=0, db_default=0
    )
    archived = models.BooleanField(default=False, db_default=False)

    def save(self, *args, update_fields=None, **kwargs):
        if update_fields is None or "data" in update_fields:
            try:
                self.question_count, self.total = draft_size(self.data)
            except (AttributeError, TypeError):
                self.question_count, self.total = 0, Decimal(0)
            if update_fields is not None:
                update_fields = {*update_fields, "question_count", "total"}
        super().save(*args, update_fields=update_fields, **kwargs)


class QuizPaperVersion(models.Model):
    quiz = models.ForeignKey(
        "Quiz", on_delete=models.CASCADE, related_name="paper_versions"
    )
    number = models.PositiveIntegerField()
    data = models.JSONField()
    question_count = models.PositiveIntegerField()
    total = models.DecimalField(max_digits=10, decimal_places=2)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-number"]
        constraints = [
            models.UniqueConstraint(
                fields=("quiz", "number"), name="unique_quiz_paper_version"
            ),
        ]


class QuizPaperDelivery(models.Model):
    version = models.ForeignKey(QuizPaperVersion, on_delete=models.RESTRICT)
    practice = models.OneToOneField(
        "Quiz",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="practice_delivery",
    )
    lesson = models.OneToOneField(
        "CourseLessonQuiz",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="paper_delivery",
    )
    contest = models.OneToOneField(
        "ContestProblem",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="paper_delivery",
    )
    time_limit = models.PositiveSmallIntegerField(default=0)
    open_at = models.DateTimeField(null=True, blank=True)
    close_at = models.DateTimeField(null=True, blank=True)
    # Empty follows the version, as deliveries made before this field did.
    review_what = models.CharField(max_length=10, blank=True, default="", db_default="")
    review_when = models.CharField(max_length=10, default="submit", db_default="submit")
    review_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                # At most one. MySQL cascades empty the link before they delete
                # the row, so requiring exactly one blocks every deletion.
                condition=(
                    Q(lesson__isnull=True, contest__isnull=True)
                    | Q(practice__isnull=True, contest__isnull=True)
                    | Q(practice__isnull=True, lesson__isnull=True)
                ),
                name="quiz_delivery_one_context",
            )
        ]


class QuizPaperSession(models.Model):
    attempt = models.OneToOneField(
        "QuizAttempt", on_delete=models.CASCADE, related_name="paper_session"
    )
    version = models.ForeignKey(QuizPaperVersion, on_delete=models.RESTRICT)
    delivery = models.ForeignKey(
        QuizPaperDelivery, on_delete=models.SET_NULL, null=True, blank=True
    )
    deadline = models.DateTimeField(null=True, blank=True)
    layout = models.JSONField()
    answers = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=0)
    results = models.JSONField(default=dict)
    pending = models.BooleanField(default=False)
    finished_at = models.DateTimeField(null=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=("finished_at", "deadline"), name="quiz_paper_due_idx")
        ]


class QuizPaperExtension(models.Model):
    """More time, attempts or a later end for one student at one place."""

    delivery = models.ForeignKey(
        QuizPaperDelivery, on_delete=models.CASCADE, related_name="extensions"
    )
    user = models.ForeignKey("Profile", on_delete=models.CASCADE, related_name="+")
    minutes = models.PositiveSmallIntegerField(default=0)
    attempts = models.PositiveSmallIntegerField(default=0)
    plays = models.PositiveSmallIntegerField(default=0, db_default=0)
    close_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("delivery", "user"), name="unique_quiz_extension"
            )
        ]


class QuizPaperRegrade(models.Model):
    """Who corrected which answers, why, and how many attempts changed."""

    quiz = models.ForeignKey(
        "Quiz", on_delete=models.CASCADE, related_name="paper_regrades"
    )
    user = models.ForeignKey(
        "Profile", on_delete=models.SET_NULL, null=True, related_name="+"
    )
    created = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=500)
    changes = models.JSONField()
    attempts = models.PositiveIntegerField()
    changed = models.PositiveIntegerField()

    class Meta:
        ordering = ["-pk"]


class QuizPaperJob(models.Model):
    """A long task (TeX, AI) run by a worker so that it holds no web process."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    owner = models.ForeignKey("Profile", on_delete=models.CASCADE, related_name="+")
    quiz = models.ForeignKey("Quiz", on_delete=models.CASCADE, related_name="+")
    action = models.CharField(max_length=10)
    state = models.CharField(max_length=10, default="queued")
    created = models.DateTimeField(auto_now_add=True, db_index=True)
    payload = models.BinaryField()
    result = models.BinaryField(null=True)


class QuizPaperAsset(models.Model):
    quiz = models.ForeignKey(
        "Quiz", on_delete=models.SET_NULL, null=True, related_name="paper_assets"
    )
    token = models.UUIDField(unique=True, editable=False)
    mime = models.CharField(max_length=30)
    content = models.BinaryField()


class QuizPaperAnswerFile(models.Model):
    """A photo or PDF of handwritten work, kept with the attempt it belongs to."""

    session = models.ForeignKey(
        QuizPaperSession, on_delete=models.CASCADE, related_name="answer_files"
    )
    question = models.CharField(max_length=140)
    token = models.UUIDField(unique=True, default=uuid4, editable=False)
    name = models.CharField(max_length=120)
    mime = models.CharField(max_length=30)
    content = models.BinaryField()
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]


class QuizPaperBankItem(models.Model):
    owner = models.ForeignKey(
        "Profile", on_delete=models.CASCADE, related_name="paper_bank"
    )
    title = models.CharField(max_length=255)
    subject = models.CharField(max_length=100, blank=True)
    topic = models.CharField(max_length=100, blank=True)
    tags = models.CharField(max_length=255, blank=True, default="")
    kind = models.CharField(max_length=2, blank=True, default="")
    import_key = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    data = models.JSONField()
    assets = models.ManyToManyField(QuizPaperAsset, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
