from decimal import Decimal, InvalidOperation

from django.db import migrations, models
from django.db.models import Q


def size(data):
    count, total = 0, Decimal(0)
    for section in data.get("sections") or ():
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


def fill(apps, schema_editor):
    Draft = apps.get_model("judge", "QuizPaperDraft")
    for pk in list(Draft.objects.values_list("pk", flat=True)):
        draft = Draft.objects.get(pk=pk)
        try:
            count, total = size(draft.data)
        except (AttributeError, TypeError):
            continue
        Draft.objects.filter(pk=pk).update(question_count=count, total=total)


class Migration(migrations.Migration):
    dependencies = [("judge", "0283_quiz_classification")]

    operations = [
        migrations.RemoveConstraint(
            model_name="quizpaperdelivery", name="quiz_delivery_one_context"
        ),
        migrations.AddConstraint(
            model_name="quizpaperdelivery",
            constraint=models.CheckConstraint(
                condition=(
                    Q(lesson__isnull=True, contest__isnull=True)
                    | Q(practice__isnull=True, contest__isnull=True)
                    | Q(practice__isnull=True, lesson__isnull=True)
                ),
                name="quiz_delivery_one_context",
            ),
        ),
        migrations.AddField(
            model_name="quizpaperdraft",
            name="archived",
            field=models.BooleanField(db_default=False, default=False),
        ),
        migrations.AddField(
            model_name="quizpaperdraft",
            name="question_count",
            field=models.PositiveIntegerField(db_default=0, default=0),
        ),
        migrations.AddField(
            model_name="quizpaperdraft",
            name="total",
            field=models.DecimalField(
                db_default=0, decimal_places=2, default=0, max_digits=10
            ),
        ),
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
