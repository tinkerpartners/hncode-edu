import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("judge", "0297_quiz_delivery_rules")]

    operations = [
        migrations.AddField(
            model_name="quizpaperextension",
            name="plays",
            field=models.PositiveSmallIntegerField(db_default=0, default=0),
        ),
        migrations.CreateModel(
            name="QuizPaperJob",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                ("action", models.CharField(max_length=10)),
                ("state", models.CharField(default="queued", max_length=10)),
                ("created", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("payload", models.BinaryField()),
                ("result", models.BinaryField(null=True)),
                (
                    "owner",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="judge.profile",
                    ),
                ),
                (
                    "quiz",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="+",
                        to="judge.quiz",
                    ),
                ),
            ],
        ),
    ]
