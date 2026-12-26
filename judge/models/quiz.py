import os
import uuid
import json
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.db import models, transaction
from django.utils.translation import gettext_lazy as _
from django.utils import timezone

from judge.models.profile import Profile
from judge.models.contest import ContestParticipation
from judge.models.course import CourseLesson, Course
from judge.utils.identity import ImmutableIdentityMixin

MAX_QUESTION_POINTS = 1000
MAX_QUIZ_TIME_LIMIT_MINUTES = 7 * 24 * 60
MAX_QUIZ_ATTEMPTS = 100
MAX_LESSON_QUIZ_POINTS = 1000


def quiz_answer_file_path(instance, filename):
    """Generate unique path for quiz answer file uploads"""
    ext = filename.split(".")[-1]
    filename = f"{uuid.uuid4()}.{ext}"
    return os.path.join("quiz_answers", str(instance.answer.attempt.id), filename)


class QuizQuestionType(models.TextChoices):
    MULTIPLE_CHOICE = "MC", _("Multiple Choice")
    MULTIPLE_ANSWER = "MA", _("Multiple Answer")
    SHORT_ANSWER = "SA", _("Short Answer")
    FILL_BLANK = "FB", _("Fill in the Blanks")
    ESSAY = "ES", _("Essay")
    TRUE_FALSE = "TF", _("True/False")


# Upper bound on the number of blanks in a single FB question. Keeps a malformed
# import from generating an unbounded editor / grading loop.
MAX_FILL_BLANKS = 20

# Percent of the question's points awarded for 1, 2, 3 and 4 correct blanks in the
# Vietnamese graduation-exam (đề tốt nghiệp THPT) format, which is always 4 parts.
FILL_LADDER_THPT = (10.0, 25.0, 50.0, 100.0)

# The scoring modes an FB question may use. The penalty-based MA strategies are
# excluded: FB has no wrong choices to penalise.
FILL_BLANK_STRATEGIES = (
    "all_or_nothing",
    "correct_only",
    "blank_weighted",
    "blank_ladder",
)


def get_fill_blanks(correct_answers):
    """Return the normalized ``blanks`` list of an FB question's correct_answers.

    Tolerates every malformed shape we might read back (None, wrong types, blanks
    with no usable answers) by dropping what it cannot use, so callers can always
    iterate the result. Returns [] when nothing valid survives.
    """
    if not isinstance(correct_answers, dict):
        return []
    blanks = correct_answers.get("blanks")
    if not isinstance(blanks, list):
        return []

    normalized = []
    for blank in blanks[:MAX_FILL_BLANKS]:
        if not isinstance(blank, dict):
            continue
        answers = blank.get("answers")
        if isinstance(answers, str):
            answers = [answers]
        if not isinstance(answers, list):
            continue
        answers = [str(a).strip() for a in answers if a is not None and str(a).strip()]
        if not answers:
            continue
        try:
            weight = float(blank.get("weight"))
        except (TypeError, ValueError):
            weight = 0.0
        if weight < 0:
            weight = 0.0

        label = blank.get("label")
        normalized.append(
            {
                "label": str(label).strip() if label else "",
                "answers": answers,
                "weight": weight,
            }
        )
    return normalized


def get_fill_ladder(correct_answers, blank_count):
    """Percent awarded for 1, 2, ... blank_count correct blanks.

    Always returns exactly ``blank_count`` floats in 0..100, so the ladder mode is
    fully defined for any number of blanks even when the stored ladder is missing,
    short or malformed — a question whose blanks were edited after the ladder was
    set must not silently change how it scores.

    The default is the graduation-exam ratio for a 4-blank question, and an even
    split otherwise.
    """
    if blank_count <= 0:
        return []

    if blank_count == len(FILL_LADDER_THPT):
        default = list(FILL_LADDER_THPT)
    else:
        default = [round(100.0 * i / blank_count, 2) for i in range(1, blank_count + 1)]

    raw = correct_answers.get("ladder") if isinstance(correct_answers, dict) else None
    if not isinstance(raw, list):
        return default

    ladder = []
    for index in range(blank_count):
        try:
            value = float(raw[index])
        except (IndexError, TypeError, ValueError):
            value = default[index]
        ladder.append(min(100.0, max(0.0, value)))
    return ladder


def parse_blank_values(raw, count):
    """Return exactly ``count`` student strings from a stored FB answer.

    The stored value is a JSON array of strings. Anything else — legacy plain
    text, truncated JSON, a shorter or longer array than the question now has —
    is padded/truncated to ``count`` rather than raising, so a question edited
    after the fact never breaks an existing attempt.
    """
    values = []
    if isinstance(raw, list):
        values = raw
    elif raw:
        try:
            parsed = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            parsed = None
        if isinstance(parsed, list):
            values = parsed

    values = ["" if v is None else str(v) for v in values][:count]
    values.extend([""] * (count - len(values)))
    return values


class QuizQuestion(models.Model):
    question_type = models.CharField(
        max_length=2, choices=QuizQuestionType.choices, verbose_name=_("Question Type")
    )

    title = models.CharField(
        max_length=255,
        verbose_name=_("Question Title"),
        help_text=_("Brief title for question management"),
    )

    content = models.TextField(
        verbose_name=_("Question Content"),
        help_text=_("The actual question text shown to students"),
    )

    # Choices for MC/MA/TF questions
    # Format: [{"id": "a", "text": "Option A"}, {"id": "b", "text": "Option B"}, ...]
    # For TF: [{"id": "true", "text": "True"}, {"id": "false", "text": "False"}]
    choices = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_("Choices"),
        help_text=_("Answer choices for MC/MA/TF questions"),
    )

    # Correct answers
    # For MC: {"answers": "b"} - single correct choice ID
    # For MA: {"answers": ["a", "c"]} - list of correct choice IDs
    # For TF: {"answers": "true"} or {"answers": "false"}
    # For SA: {"type": "exact"|"regex", "answers": ["5", "five"], "case_sensitive": false}
    # For FB: {"type": "exact", "case_sensitive": false,
    #          "blanks": [{"label": "Blank label", "answers": ["50"], "weight": 25}, ...],
    #          "ladder": [10, 25, 50, 100]}
    #         Each blank keeps SA's OR semantics: "answers" lists equivalent forms of
    #         that ONE blank. The blanks themselves are ANDed and graded individually.
    #         "weight" is the blank's share under the blank_weighted strategy (percent,
    #         normalized by the sum of all weights). "ladder" is the percent awarded for
    #         1, 2, ... N correct blanks under blank_ladder. Both are ignored by the
    #         other strategies; see get_fill_ladder() for the defaults.
    # For ES: null (essay questions don't have predefined answers)
    correct_answers = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_("Correct Answers"),
        help_text=_("Correct answer(s) for the question"),
    )

    # Public visibility
    is_public = models.BooleanField(
        default=False,
        verbose_name=_("Is Public"),
        help_text=_("Whether this question is publicly visible"),
    )

    # Explanation shown after quiz completion
    explanation = models.TextField(
        blank=True,
        verbose_name=_("Explanation"),
        help_text=_("Explanation shown to students after completion"),
    )

    # Shuffle choices for this question
    shuffle_choices = models.BooleanField(
        default=False,
        verbose_name=_("Shuffle Choices"),
        help_text=_("Randomize choice order for this question"),
    )

    # Grading strategy for Multiple Answer and Fill in the Blanks questions.
    # The first four are MA's; the last two are FB-only. all_or_nothing and
    # correct_only are shared, and mean the same thing for both.
    GRADING_STRATEGY_CHOICES = [
        ("all_or_nothing", _("All or Nothing")),
        ("partial_credit", _("Partial Credit (with penalty)")),
        ("right_minus_wrong", _("Right Minus Wrong")),
        ("correct_only", _("Correct Only (no penalty)")),
        ("blank_weighted", _("Correct Blanks Only (custom weights)")),
        ("blank_ladder", _("Blanks Ladder (graduation-exam ratio)")),
    ]

    grading_strategy = models.CharField(
        max_length=20,
        choices=GRADING_STRATEGY_CHOICES,
        default="all_or_nothing",
        verbose_name=_("Grading Strategy"),
        help_text=_(
            "How to calculate score for multiple answer and fill in the blanks questions"
        ),
    )

    # Tags for categorization - stored as comma-separated string for simplicity and searchability
    subject = models.CharField(
        max_length=100, blank=True, default="", verbose_name=_("Subject")
    )
    topic = models.CharField(
        max_length=100, blank=True, default="", verbose_name=_("Topic")
    )
    tags = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_("Tags"),
        help_text=_("Comma-separated tags for categorizing questions"),
    )

    authors = models.ManyToManyField(
        Profile,
        verbose_name=_("authors"),
        blank=True,
        related_name="authored_quiz_questions",
        help_text=_(
            "These users will be able to edit the question and be listed as authors"
        ),
    )

    curators = models.ManyToManyField(
        Profile,
        verbose_name=_("curators"),
        blank=True,
        related_name="curated_quiz_questions",
        help_text=_(
            "These users will be able to edit the question, but not be listed as authors"
        ),
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))

    class Meta:
        verbose_name = _("Quiz Question")
        verbose_name_plural = _("Quiz Questions")
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["question_type"]),
            models.Index(fields=["is_public"]),
        ]

    def __str__(self):
        return f"Q{self.pk}: {self.title}" if self.pk else self.title

    def is_editor(self, profile):
        """Check if profile is an editor (author or curator)"""
        return (
            self.authors.filter(id=profile.id) | self.curators.filter(id=profile.id)
        ).exists()

    def is_editable_by(self, user):
        """Check if user can edit (editor or superuser)"""
        if not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        return self.is_editor(user.profile)

    def get_tags_list(self):
        """Return tags as a list by splitting on comma"""
        if not self.tags:
            return []
        return [tag.strip() for tag in self.tags.split(",") if tag.strip()]

    def has_tag(self, tag):
        """Check if question has a specific tag"""
        return tag.lower() in [t.lower() for t in self.get_tags_list()]

    def get_choices_for_attempt(self, seed=None):
        """
        Get choices for this question, shuffled if configured.

        Args:
            seed: Random seed for consistent shuffling per attempt

        Returns:
            List of choices, shuffled if shuffle_choices is True
        """
        if not self.choices or not isinstance(self.choices, list):
            return self.choices

        if not self.shuffle_choices:
            return self.choices

        # Use seed for consistent shuffling per attempt
        import random

        choices_copy = self.choices.copy()
        if seed is not None:
            random.Random(seed).shuffle(choices_copy)
        else:
            random.shuffle(choices_copy)
        return choices_copy

    def get_blanks(self):
        """Normalized blank definitions for an FB question ([] for other types)."""
        if self.question_type != "FB":
            return []
        return get_fill_blanks(self.correct_answers)

    def auto_grade(self):
        """
        Re-grade all quiz attempts that include this question.
        """
        # Get all answers for this question across all attempts
        answers_to_regrade = QuizAnswer.objects.filter(
            question=self, attempt__is_submitted=True
        )

        updated_count = 0
        for answer in answers_to_regrade:
            # Each answer has its own auto_grade method
            if answer.auto_grade():
                updated_count += 1

        return updated_count


class Quiz(models.Model):
    """Collection of questions forming a quiz"""

    is_sectioned = models.BooleanField(default=False)
    subject = models.CharField(
        max_length=100, blank=True, default="", verbose_name=_("Subject")
    )
    topic = models.CharField(
        max_length=100, blank=True, default="", verbose_name=_("Topic")
    )
    tags = models.CharField(
        max_length=255, blank=True, default="", verbose_name=_("Tags")
    )

    code = models.SlugField(
        max_length=20,
        unique=True,
        validators=[
            RegexValidator("^[a-z0-9_]+$", _("Quiz code must be ^[a-z0-9_]+$"))
        ],
        verbose_name=_("quiz code"),
        help_text=_("A short, unique code for the quiz, used in the URL after /quiz/"),
    )

    title = models.CharField(
        max_length=255,
        verbose_name=_("Quiz Title"),
        db_index=True,
        help_text=_("The full title of the quiz, as shown in the quiz list"),
    )

    description = models.TextField(
        blank=True,
        verbose_name=_("Description"),
        help_text=_("Instructions or description shown before starting"),
    )

    # Time limit in minutes, 0 means no limit
    time_limit = models.IntegerField(
        default=0,
        validators=[
            MinValueValidator(0),
            MaxValueValidator(MAX_QUIZ_TIME_LIMIT_MINUTES),
        ],
        verbose_name=_("Time Limit (minutes)"),
        help_text=_("0 for no time limit; maximum %(max)s minutes")
        % {"max": MAX_QUIZ_TIME_LIMIT_MINUTES},
    )

    # Quiz configuration
    shuffle_questions = models.BooleanField(
        default=False,
        verbose_name=_("Shuffle Questions"),
        help_text=_("Randomize question order for each attempt"),
    )

    is_shown_correctness = models.BooleanField(
        default=True,
        verbose_name=_("Show Correctness"),
        help_text=_(
            "Whether per-question correctness (right/wrong) is shown after submission. "
            "Score is always shown."
        ),
    )

    is_shown_answer = models.BooleanField(
        default=False,
        verbose_name=_("Show Answers"),
        help_text=_(
            "Whether correct answers and explanations are shown to students after submission"
        ),
    )

    # Questions linked via M2M relationship
    questions = models.ManyToManyField(
        QuizQuestion,
        through="QuizQuestionAssignment",
        related_name="quizzes",
        verbose_name=_("Questions"),
    )

    # Multiple creators support - similar to Problem model
    authors = models.ManyToManyField(
        Profile,
        verbose_name=_("authors"),
        blank=True,
        related_name="authored_quizzes",
        help_text=_(
            "These users will be able to edit the quiz and be listed as authors"
        ),
    )

    curators = models.ManyToManyField(
        Profile,
        verbose_name=_("curators"),
        blank=True,
        related_name="curated_quizzes",
        help_text=_(
            "These users will be able to edit the quiz, but not be listed as authors"
        ),
    )

    testers = models.ManyToManyField(
        Profile,
        verbose_name=_("testers"),
        blank=True,
        related_name="tested_quizzes",
        help_text=_(
            "These users will be able to view and test the quiz, but not edit it"
        ),
    )

    is_public = models.BooleanField(
        default=False,
        verbose_name=_("publicly visible"),
        help_text=_("Whether the quiz is publicly visible to all users"),
    )

    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Created At"))

    class Meta:
        verbose_name = _("Quiz")
        verbose_name_plural = _("Quizzes")
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.code} - {self.title}" if self.code else self.title

    def get_absolute_url(self):
        """Get the URL for this quiz"""
        from django.urls import reverse

        return reverse("quiz_detail", args=[self.code])

    def is_editor(self, profile):
        """Check if profile is an editor (author or curator)"""
        return (
            self.authors.filter(id=profile.id) | self.curators.filter(id=profile.id)
        ).exists()

    def is_editable_by(self, user):
        """Check if user can edit (editor or superuser)"""
        if not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        return self.is_editor(user.profile)

    def is_tester(self, profile):
        """Check if profile is a tester"""
        return self.testers.filter(id=profile.id).exists()

    def is_accessible_by(self, user, in_contest=True):
        """
        Check if user can access this quiz at /quiz/<code>/.

        Returns True if:
        - Quiz is public
        - User is superuser
        - User is an editor (author/curator)
        - User is a tester
        - User is actively participating in a contest containing this quiz
          (only when in_contest is True, respects the "Out Contest" toggle)

        Course/lesson access is handled by LessonQuizMixin (lesson-scoped URLs).
        """
        if self.is_public:
            return True

        if not user or not user.is_authenticated:
            return False

        if user.is_superuser:
            return True

        if self.is_editor(user.profile):
            return True

        if self.is_tester(user.profile):
            return True

        # Allow access if user is in contest mode and the contest contains this quiz
        # (mirrors Problem.is_accessible_by behavior)
        current = user.profile.current_contest_id
        if not in_contest or current is None:
            return False

        from judge.models.contest import ContestProblem

        return ContestProblem.objects.filter(
            quiz=self, contest__users__id=current
        ).exists()

    def get_questions(self):
        """
        Get all questions for this quiz in order.
        Returns QuerySet of QuizQuestionAssignment with related questions.
        """
        return self.quiz_questions.select_related("question").order_by("order")

    def get_total_points(self):
        """Calculate total points for this quiz"""
        if self.is_sectioned:
            return self.paper_versions.values_list("total", flat=True).first() or 0
        return self.quiz_questions.aggregate(total=models.Sum("points"))["total"] or 0

    def get_question_count(self):
        """Get the number of questions in this quiz"""
        if self.is_sectioned:
            return (
                self.paper_versions.values_list("question_count", flat=True).first()
                or 0
            )
        return self.quiz_questions.count()

    def get_best_score(self, profile):
        """Get the best score for a user on this quiz"""
        best_attempt = (
            QuizAttempt.objects.filter(user=profile, quiz=self, is_submitted=True)
            .order_by("-score")
            .first()
        )
        return best_attempt.score if best_attempt else None

    def regrade_all_attempts(self):
        """
        Regrade all submitted attempts for this quiz.
        Re-runs auto_grade on each answer and recalculates scores.
        Also updates contest participation scores if attempts are linked to contests.
        Returns the number of attempts regraded.
        """
        if self.is_sectioned:
            return 0
        attempts = QuizAttempt.objects.filter(
            quiz=self, is_submitted=True
        ).select_related("contest_participation")
        count = 0
        participations_to_update = set()

        for attempt in attempts:
            # Re-grade each answer
            for answer in attempt.answers.all():
                answer.auto_grade()
            # Recalculate the attempt score
            attempt.calculate_score()
            count += 1

            # Track contest participations that need updating
            if attempt.contest_participation:
                participations_to_update.add(attempt.contest_participation)

        # Update all affected contest participations
        for participation in participations_to_update:
            participation.recompute_results()

        return count

    def show_answers(self, user):
        """
        Check if answers and explanations should be shown to a user.

        Returns True if:
        - User is superuser
        - User is an editor of this quiz
        - is_shown_answer is True and user has submitted the quiz
        """
        if not user or not user.is_authenticated:
            return False

        if user.is_superuser:
            return True

        if hasattr(user, "profile") and self.is_editor(user.profile):
            return True

        if self.is_shown_answer:
            # Check if user has a submitted attempt
            return QuizAttempt.objects.filter(
                user=user.profile, quiz=self, is_submitted=True
            ).exists()

        return False

    def show_correctness(self, user):
        """
        Check if per-question correctness (right/wrong) should be shown.

        Returns True if:
        - User is superuser
        - User is an editor of this quiz
        - is_shown_correctness is True
        """
        if not user or not user.is_authenticated:
            return False

        if user.is_superuser:
            return True

        if hasattr(user, "profile") and self.is_editor(user.profile):
            return True

        return self.is_shown_correctness

    def should_hide_result(self, user, contest_problem=None, lesson_quiz=None):
        """Check if results should be hidden from this user in the given context."""
        if not user or not user.is_authenticated:
            return False
        if user.is_superuser:
            return False
        if hasattr(user, "profile") and self.is_editor(user.profile):
            return False
        if contest_problem and contest_problem.is_result_hidden:
            return not contest_problem.contest.is_editable_by(user)
        if lesson_quiz and lesson_quiz.is_result_hidden:
            return not Course.is_editable_by(lesson_quiz.lesson.course, user.profile)
        return False


class QuizQuestionAssignment(ImmutableIdentityMixin, models.Model):
    immutable_identity_fields = ("quiz_id", "question_id")

    """
    M2M relationship between Quiz and QuizQuestion.
    Allows same question to have different points in different quizzes.
    """

    quiz = models.ForeignKey(
        Quiz, on_delete=models.CASCADE, related_name="quiz_questions"
    )

    question = models.ForeignKey(
        QuizQuestion, on_delete=models.CASCADE, related_name="question_assignments"
    )

    points = models.IntegerField(
        default=1,
        validators=[MinValueValidator(0), MaxValueValidator(MAX_QUESTION_POINTS)],
        verbose_name=_("Points"),
        help_text=_("Points for this question in this quiz (max %(max)s)")
        % {"max": MAX_QUESTION_POINTS},
    )

    order = models.IntegerField(
        default=0,
        verbose_name=_("Order"),
        help_text=_("Display order in quiz (if not shuffled)"),
    )

    class Meta:
        verbose_name = _("Quiz Question Assignment")
        verbose_name_plural = _("Quiz Question Assignments")
        unique_together = ("quiz", "question")
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.quiz.title} - {self.question.title} ({self.points} pts)"

    def save(self, *args, **kwargs):
        self.validate_immutable_identity()
        super().save(*args, **kwargs)


class CourseLessonQuiz(ImmutableIdentityMixin, models.Model):
    """Links quizzes to course lessons"""

    immutable_identity_fields = ("lesson_id", "quiz_id")

    lesson = models.ForeignKey(
        CourseLesson, on_delete=models.CASCADE, related_name="lesson_quizzes"
    )

    quiz = models.ForeignKey(
        Quiz,
        verbose_name=_("quiz"),
        on_delete=models.CASCADE,
        related_name="course_lessons",
    )

    max_attempts = models.IntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(MAX_QUIZ_ATTEMPTS)],
        verbose_name=_("Max Attempts"),
        help_text=_("0 for unlimited attempts; maximum %(max)s")
        % {"max": MAX_QUIZ_ATTEMPTS},
    )

    # Points for completing this quiz in the lesson context
    points = models.IntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(MAX_LESSON_QUIZ_POINTS)],
        verbose_name=_("Lesson Points"),
        help_text=_("Points awarded in lesson for completing quiz (max %(max)s)")
        % {"max": MAX_LESSON_QUIZ_POINTS},
    )

    order = models.IntegerField(
        default=0, verbose_name=_("Order"), help_text=_("Display order in lesson")
    )

    is_visible = models.BooleanField(default=True, verbose_name=_("Visible"))
    is_result_hidden = models.BooleanField(
        default=False,
        verbose_name=_("Hide Results"),
        help_text=_("Hide quiz results from students after submission"),
    )

    class Meta:
        verbose_name = _("Course Lesson Quiz")
        verbose_name_plural = _("Course Lesson Quizzes")
        unique_together = ("lesson", "quiz")
        ordering = ["order", "id"]

    def __str__(self):
        return f"{self.lesson.title} - {self.quiz.title}"

    def clean(self):
        super().clean()
        if (
            self.quiz_id
            and self.quiz.is_sectioned
            and not self.quiz.paper_versions.exists()
        ):
            raise ValidationError(
                {"quiz": _("Publish a Quiz version before assigning it to a lesson.")}
            )

    def save(self, *args, **kwargs):
        self.validate_immutable_identity()
        if self._state.adding and self.quiz_id and self.quiz.is_sectioned:
            from judge.models.quiz_paper import QuizPaperDelivery

            with transaction.atomic():
                self.clean()
                version = self.quiz.paper_versions.defer("data").first()
                draft = getattr(self.quiz, "paper_draft", None)
                minutes = draft.data.get("minutes") if draft else 0
                if type(minutes) is not int or not 0 <= minutes <= 1440:
                    minutes = 0
                super().save(*args, **kwargs)
                QuizPaperDelivery.objects.create(
                    lesson=self, version=version, time_limit=minutes
                )
        else:
            super().save(*args, **kwargs)
        # Mark all users for recalculation when lesson content changes
        from judge.utils.course_prerequisites import mark_course_for_recalculation

        mark_course_for_recalculation(self.lesson.course)

    def delete(self, *args, **kwargs):
        course = self.lesson.course
        super().delete(*args, **kwargs)
        # Mark all users for recalculation when lesson content changes
        from judge.utils.course_prerequisites import mark_course_for_recalculation

        mark_course_for_recalculation(course)

    def get_attempts_count(self, user):
        """Count user's attempts for this quiz in this lesson"""
        if not user or not user.is_authenticated:
            return 0
        return QuizAttempt.objects.filter(
            user=user.profile, quiz=self.quiz, lesson_quiz=self
        ).count()

    def get_best_score(self, user):
        """Get user's highest score across all attempts for this quiz in this lesson"""
        if not user or not user.is_authenticated:
            return None
        best_attempt = (
            QuizAttempt.objects.filter(
                user=user.profile, quiz=self.quiz, lesson_quiz=self, is_submitted=True
            )
            .order_by("-score")
            .first()
        )
        return best_attempt.score if best_attempt else None

    def can_attempt(self, user):
        """
        Check if user can start a new attempt for this quiz in this lesson.

        Returns True if:
        - Quiz is visible
        - User has access to the course
        - max_attempts is 0 (unlimited) or user hasn't exceeded limit
        """
        if not user or not user.is_authenticated:
            return False

        if not self.is_visible:
            return False

        # Check course access
        if not Course.is_accessible_by(self.lesson.course, user.profile):
            return False

        # Check attempt limit
        if self.max_attempts > 0:
            attempts_count = self.get_attempts_count(user)
            if attempts_count >= self.max_attempts:
                return False

        return True


class QuizAttempt(models.Model):
    """Tracks individual quiz attempts by users"""

    user = models.ForeignKey(
        Profile, on_delete=models.CASCADE, related_name="quiz_attempts"
    )

    quiz = models.ForeignKey(Quiz, on_delete=models.CASCADE, related_name="attempts")

    # Link to contest participation if this is a contest quiz
    contest_participation = models.ForeignKey(
        ContestParticipation,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="quiz_attempts",
    )

    # Link to lesson quiz if this is a lesson quiz
    lesson_quiz = models.ForeignKey(
        CourseLessonQuiz,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="attempts",
    )

    # Attempt number for this user/quiz combination (1, 2, 3, etc.)
    attempt_number = models.IntegerField(default=1, verbose_name=_("Attempt Number"))

    start_time = models.DateTimeField(auto_now_add=True, verbose_name=_("Start Time"))

    end_time = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_("End Time"),
        help_text=_("When submitted or timed out"),
    )

    # Store the actual time limit for this attempt (in case quiz settings change)
    time_limit_minutes = models.IntegerField(
        default=0,
        validators=[
            MinValueValidator(0),
            MaxValueValidator(MAX_QUIZ_TIME_LIMIT_MINUTES),
        ],
        verbose_name=_("Time Limit (minutes)"),
    )

    is_submitted = models.BooleanField(default=False, verbose_name=_("Is Submitted"))

    # Scoring
    score = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, verbose_name=_("Score")
    )

    max_score = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        verbose_name=_("Max Score"),
    )

    class Meta:
        verbose_name = _("Quiz Attempt")
        verbose_name_plural = _("Quiz Attempts")
        ordering = ["-start_time"]
        indexes = [
            models.Index(fields=["user", "quiz"]),
            models.Index(fields=["quiz", "is_submitted"]),
        ]

    def __str__(self):
        return f"{self.user.user.username} - {self.quiz.title} - Attempt #{self.attempt_number}"

    def is_accessible_by(self, user):
        if not user or not user.is_authenticated:
            return False

        if user.is_superuser:
            return True

        profile = getattr(user, "profile", None)
        if profile and self.user_id == profile.id:
            return True

        if profile and self.quiz.is_editor(profile):
            return True

        if (
            self.contest_participation_id
            and self.contest_participation.contest.is_editable_by(user)
        ):
            return True

        return False

    @property
    def duration(self):
        """
        Get the duration of this attempt.
        Returns timedelta if submitted, None otherwise.
        """
        if self.end_time and self.start_time:
            return self.end_time - self.start_time
        return None

    def time_remaining(self):
        """
        Calculate remaining time for this attempt in seconds.
        Returns None if no time limit, 0 if expired or submitted.
        """
        if not self.time_limit_minutes:
            return None

        if self.is_submitted:
            return 0

        elapsed = (timezone.now() - self.start_time).total_seconds()
        remaining = (self.time_limit_minutes * 60) - elapsed
        return int(max(0, remaining))

    def is_expired(self):
        """Check if attempt has exceeded time limit"""
        if not self.time_limit_minutes or self.is_submitted:
            return False

        time_elapsed = timezone.now() - self.start_time
        return time_elapsed.total_seconds() > (self.time_limit_minutes * 60)

    def calculate_score(self):
        """Calculate and update the score for this attempt"""
        # Sum points from all answers
        total_score = sum(answer.points for answer in self.answers.all())

        # Get max score from quiz
        max_score = self.quiz.get_total_points()

        self.score = total_score
        self.max_score = max_score
        self.save(update_fields=["score", "max_score"])

        return total_score, max_score

    def get_questions(self):
        """
        Get the questions for this attempt.
        Returns list of QuizQuestion objects, shuffled if quiz.shuffle_questions is True.
        Uses attempt.id as seed for consistent ordering per attempt.
        """
        import random

        assignments = list(
            self.quiz.quiz_questions.select_related("question").order_by("order")
        )

        if self.quiz.shuffle_questions:
            # Use attempt id as seed for consistent shuffling
            random.Random(self.id).shuffle(assignments)

        return [a.question for a in assignments]

    def get_question_assignments(self):
        """
        Get question assignments with points for this attempt.
        Returns list of QuizQuestionAssignment objects.
        """
        import random

        assignments = list(
            self.quiz.quiz_questions.select_related("question").order_by("order")
        )

        if self.quiz.shuffle_questions:
            random.Random(self.id).shuffle(assignments)

        return assignments

    def auto_submit(self):
        """
        Auto-submit this attempt when time expires.
        Grades all answers and marks the attempt as submitted.
        """
        if self.is_submitted or self.quiz.is_sectioned:
            return
        from judge.utils.quiz_submission import finish_regular_attempt

        with transaction.atomic():
            attempt = QuizAttempt.objects.select_for_update().get(pk=self.pk)
            finish_regular_attempt(attempt)
            for field in ("is_submitted", "end_time", "score", "max_score"):
                setattr(self, field, getattr(attempt, field))


class QuizAnswer(models.Model):
    """
    Individual answer to a quiz question.
    Unified answer field stores all types of answers as JSON/text.
    """

    attempt = models.ForeignKey(
        QuizAttempt, on_delete=models.CASCADE, related_name="answers"
    )

    question = models.ForeignKey(
        QuizQuestion, on_delete=models.CASCADE, related_name="answers"
    )

    # Unified answer field - stores different types:
    # - MC: single choice ID (string)
    # - MA: list of choice IDs (JSON array)
    # - TF: 'true' or 'false' (string)
    # - SA: text answer (string)
    # - FB: one string per blank, in blank order (JSON array)
    # - ES: essay text (long string)
    answer = models.TextField(
        blank=True,
        verbose_name=_("Answer"),
        help_text=_("Student's answer (format depends on question type)"),
    )

    # Grading fields
    points = models.FloatField(
        default=0,
        validators=[MinValueValidator(0)],
        verbose_name=_("Points"),
        help_text=_("Points awarded for this answer"),
    )

    is_correct = models.BooleanField(
        null=True,
        blank=True,
        verbose_name=_("Is Correct"),
        help_text=_("Auto-graded or manually graded result"),
    )

    partial_credit = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        verbose_name=_("Partial Credit"),
        help_text=_("0.0 to 1.0 for partial credit"),
    )

    feedback = models.TextField(
        blank=True,
        verbose_name=_("Feedback"),
        help_text=_("Instructor feedback for this answer"),
    )

    # Timestamps
    answered_at = models.DateTimeField(auto_now=True, verbose_name=_("Answered At"))

    graded_at = models.DateTimeField(null=True, blank=True, verbose_name=_("Graded At"))

    graded_by = models.ForeignKey(
        Profile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="graded_quiz_answers",
        verbose_name=_("Graded By"),
    )

    class Meta:
        verbose_name = _("Quiz Answer")
        verbose_name_plural = _("Quiz Answers")
        unique_together = ("attempt", "question")
        ordering = ["attempt", "question"]

    def __str__(self):
        return f"{self.attempt} - {self.question.title}"

    def auto_grade(self):
        """
        Auto-grade this answer based on the question's correct answers.

        Returns:
            True if the answer was auto-graded (even if incorrect)
            False if the answer cannot be auto-graded (e.g., essay)
        """
        from judge.utils.quiz_grading import auto_grade_answer

        return auto_grade_answer(self)

    def get_formatted_answer(self):
        """Get human-readable version of the answer"""
        if self.question.question_type in ["MC", "TF"]:
            # For single choice, look up the text from choices
            if (
                self.question.choices
                and isinstance(self.question.choices, list)
                and self.answer
            ):
                for choice in self.question.choices:
                    if choice["id"] == self.answer:
                        return choice["text"]

        elif self.question.question_type == "MA":
            # For multiple answer, look up texts for all selected choices
            if (
                self.question.choices
                and isinstance(self.question.choices, list)
                and self.answer
            ):
                try:
                    selected_ids = (
                        json.loads(self.answer)
                        if isinstance(self.answer, str)
                        else self.answer
                    )
                    selected_texts = []
                    for choice in self.question.choices:
                        if choice["id"] in selected_ids:
                            selected_texts.append(choice["text"])
                    return ", ".join(selected_texts)
                except:
                    pass

        elif self.question.question_type == "FB":
            blanks = get_fill_blanks(self.question.correct_answers)
            values = parse_blank_values(self.answer, len(blanks))
            parts = []
            for index, (blank, value) in enumerate(zip(blanks, values), start=1):
                label = blank["label"] or _("Blank %(n)s") % {"n": index}
                parts.append(f"{label}: {value}")
            if parts:
                return "; ".join(parts)

        return self.answer

    def get_blank_details(self):
        """Per-blank breakdown of an FB answer, for result / grading templates.

        Returns a list of dicts: number, label, value (what the student typed),
        answers (the accepted alternatives) and is_correct. Empty list for any
        other question type.
        """
        if self.question.question_type != "FB":
            return []

        from judge.utils.quiz_grading import evaluate_blanks

        return [
            {
                "number": index,
                "label": result["blank"]["label"] or _("Blank %(n)s") % {"n": index},
                "value": result["value"],
                "answers": result["blank"]["answers"],
                "is_correct": result["is_correct"],
            }
            for index, result in enumerate(evaluate_blanks(self), start=1)
        ]

    def get_max_points(self):
        """Get the maximum points for this answer based on quiz assignment"""
        try:
            assignment = QuizQuestionAssignment.objects.get(
                quiz=self.attempt.quiz, question=self.question
            )
            return assignment.points
        except QuizQuestionAssignment.DoesNotExist:
            return 1.0  # Default fallback if no assignment found


class QuizAnswerFile(models.Model):
    """File attachments for essay answers"""

    answer = models.ForeignKey(
        QuizAnswer, on_delete=models.CASCADE, related_name="files"
    )

    file = models.FileField(upload_to=quiz_answer_file_path, verbose_name=_("File"))

    original_filename = models.CharField(
        max_length=255, verbose_name=_("Original Filename")
    )

    uploaded_at = models.DateTimeField(auto_now_add=True, verbose_name=_("Uploaded At"))

    class Meta:
        verbose_name = _("Quiz Answer File")
        verbose_name_plural = _("Quiz Answer Files")
        ordering = ["uploaded_at"]

    def __str__(self):
        return f"{self.answer} - {self.original_filename}"

    def save(self, *args, **kwargs):
        if self.file and not self.original_filename:
            self.original_filename = self.file.name
        super().save(*args, **kwargs)

    def get_file_size(self):
        """Return file size in human-readable format"""
        try:
            size = self.file.size
        except (OSError, ValueError):
            return "Unknown"

        for unit in ["B", "KB", "MB", "GB"]:
            if size < 1024:
                return f"{size:.1f} {unit}"
            size /= 1024
        return f"{size:.1f} TB"

    def get_file_extension(self):
        """Return file extension"""
        if self.original_filename:
            parts = self.original_filename.rsplit(".", 1)
            if len(parts) > 1:
                return parts[1].lower()
        return ""


class BestQuizAttempt(models.Model):
    """
    Caches the best quiz attempt for each user/lesson_quiz pair.
    Updated when a quiz attempt is submitted and has a better score.
    """

    user = models.ForeignKey(
        Profile,
        on_delete=models.CASCADE,
        related_name="best_quiz_attempts",
        verbose_name=_("user"),
    )
    lesson_quiz = models.ForeignKey(
        CourseLessonQuiz,
        on_delete=models.CASCADE,
        related_name="best_attempts",
        verbose_name=_("lesson quiz"),
    )
    attempt = models.ForeignKey(
        QuizAttempt,
        on_delete=models.CASCADE,
        related_name="+",
        verbose_name=_("best attempt"),
    )
    score = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name=_("score"),
        help_text=_("Best score achieved"),
    )
    max_score = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
        verbose_name=_("max score"),
        help_text=_("Maximum possible score"),
    )

    class Meta:
        unique_together = ("user", "lesson_quiz")
        verbose_name = _("Best Quiz Attempt")
        verbose_name_plural = _("Best Quiz Attempts")
        indexes = [
            models.Index(fields=["user", "lesson_quiz"]),
        ]

    def __str__(self):
        return f"{self.user.user.username} - {self.lesson_quiz.quiz.title}: {self.score}/{self.max_score}"

    def save(self, *args, **kwargs):
        # Track if score changed for triggering lesson grade updates
        old_score = 0
        if self.pk:
            try:
                old_instance = BestQuizAttempt.objects.get(pk=self.pk)
                old_score = float(old_instance.score)
            except BestQuizAttempt.DoesNotExist:
                pass

        super().save(*args, **kwargs)

        # If score changed, trigger lesson grade update
        if abs(float(self.score) - old_score) > 0.001:
            self._update_lesson_grade()

    def _update_lesson_grade(self):
        """Update lesson grade for the lesson containing this quiz."""
        from judge.utils.course_prerequisites import update_lesson_grade
        from judge.models.course import CourseRole

        lesson = self.lesson_quiz.lesson
        course = lesson.course

        # Check if user is enrolled in this course
        if CourseRole.objects.filter(course=course, user=self.user).exists():
            update_lesson_grade(self.user, lesson)

    @classmethod
    def update_from_attempt(cls, attempt):
        """
        Recalculate best quiz attempt for a user/lesson_quiz after an attempt is submitted.
        Only updates lesson progress for attempts made within a lesson context.
        Standalone and contest attempts do not propagate to lesson progress.

        Args:
            attempt: QuizAttempt object that was just submitted

        Returns:
            BestQuizAttempt object if updated/created, None otherwise
        """
        if not attempt.is_submitted:
            return None

        if not attempt.lesson_quiz:
            # Standalone or contest attempt — do not propagate to any lesson context
            return None

        return cls.recalculate_for_user_lesson_quiz(
            attempt.user_id, attempt.lesson_quiz_id
        )

    @classmethod
    def recalculate_for_user_lesson_quiz(cls, user_id, lesson_quiz_id):
        """
        Recalculate the best quiz attempt for a user/lesson_quiz pair.
        Only counts attempts made within this specific lesson context.

        Args:
            user_id: Profile ID
            lesson_quiz_id: CourseLessonQuiz ID

        Returns:
            BestQuizAttempt object, or None if no attempts exist
        """
        # Get the lesson_quiz to find the quiz_id
        try:
            lesson_quiz = CourseLessonQuiz.objects.select_related("quiz").get(
                id=lesson_quiz_id
            )
        except CourseLessonQuiz.DoesNotExist:
            return None

        # Find the best submitted attempt for this user in this lesson context only.
        # One still waiting for its essay marks has no score and is not a zero.
        best_attempt = (
            QuizAttempt.objects.filter(
                user_id=user_id,
                quiz_id=lesson_quiz.quiz_id,
                lesson_quiz=lesson_quiz,
                is_submitted=True,
                score__isnull=False,
            )
            .order_by("-score")
            .first()
        )

        if not best_attempt:
            # No attempts exist, delete any stale cache
            cls.objects.filter(user_id=user_id, lesson_quiz_id=lesson_quiz_id).delete()
            return None

        max_score = (
            best_attempt.max_score
            if lesson_quiz.quiz.is_sectioned
            else lesson_quiz.quiz.get_total_points()
        )

        # Update or create the best attempt record
        best_cache, created = cls.objects.update_or_create(
            user_id=user_id,
            lesson_quiz_id=lesson_quiz_id,
            defaults={
                "attempt": best_attempt,
                "score": best_attempt.score or 0,
                "max_score": max_score,
            },
        )

        return best_cache
