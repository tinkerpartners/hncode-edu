import django.db.models.deletion
from django.db import migrations, models


def key(name="id"):
    return models.AutoField(
        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
    )


class Migration(migrations.Migration):
    dependencies = [("judge", "0296_quiz_delivery_lifecycle")]

    operations = [
        migrations.AddField(
            model_name="quizpaperdelivery",
            name="open_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="quizpaperdelivery",
            name="close_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="quizpaperdelivery",
            name="review_what",
            field=models.CharField(
                blank=True, db_default="", default="", max_length=10
            ),
        ),
        migrations.AddField(
            model_name="quizpaperdelivery",
            name="review_when",
            field=models.CharField(
                db_default="submit", default="submit", max_length=10
            ),
        ),
        migrations.AddField(
            model_name="quizpaperdelivery",
            name="review_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="QuizPaperExtension",
            fields=[
                ("id", key()),
                ("minutes", models.PositiveSmallIntegerField(default=0)),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("close_at", models.DateTimeField(blank=True, null=True)),
                (
                    "delivery",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="extensions",
                        to="judge.quizpaperdelivery",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="judge.profile",
                    ),
                ),
            ],
        ),
        migrations.AddConstraint(
            model_name="quizpaperextension",
            constraint=models.UniqueConstraint(
                fields=("delivery", "user"), name="unique_quiz_extension"
            ),
        ),
        migrations.CreateModel(
            name="QuizPaperRegrade",
            fields=[
                ("id", key()),
                ("created", models.DateTimeField(auto_now_add=True)),
                ("reason", models.CharField(max_length=500)),
                ("changes", models.JSONField()),
                ("attempts", models.PositiveIntegerField()),
                ("changed", models.PositiveIntegerField()),
                (
                    "quiz",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="paper_regrades",
                        to="judge.quiz",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="judge.profile",
                    ),
                ),
            ],
            options={"ordering": ["-pk"]},
        ),
    ]
