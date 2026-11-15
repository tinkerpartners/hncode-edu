from django.db import models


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


class QuizPaperSession(models.Model):
    attempt = models.OneToOneField(
        "QuizAttempt", on_delete=models.CASCADE, related_name="paper_session"
    )
    version = models.ForeignKey(QuizPaperVersion, on_delete=models.RESTRICT)
    deadline = models.DateTimeField()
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
    data = models.JSONField()
    assets = models.ManyToManyField(QuizPaperAsset, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]
