from django.db import models
from django.db.models import Q


class QuizPaperDraft(models.Model):
    quiz = models.OneToOneField(
        "Quiz", on_delete=models.CASCADE, related_name="paper_draft"
    )
    data = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=0)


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

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(practice__isnull=False, lesson__isnull=True, contest__isnull=True)
                    | Q(
                        practice__isnull=True,
                        lesson__isnull=False,
                        contest__isnull=True,
                    )
                    | Q(
                        practice__isnull=True,
                        lesson__isnull=True,
                        contest__isnull=False,
                    )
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


class QuizPaperAsset(models.Model):
    quiz = models.ForeignKey(
        "Quiz", on_delete=models.SET_NULL, null=True, related_name="paper_assets"
    )
    token = models.UUIDField(unique=True, editable=False)
    mime = models.CharField(max_length=30)
    content = models.BinaryField()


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
