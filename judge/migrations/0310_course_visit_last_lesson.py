import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("judge", "0309_strict_counter_reset_event")]

    operations = [
        migrations.AddField(
            model_name="coursevisit",
            name="last_lesson",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="judge.courselesson",
            ),
        ),
    ]
