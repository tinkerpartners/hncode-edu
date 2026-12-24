from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("judge", "0310_course_visit_last_lesson")]

    operations = [
        migrations.AddField(
            model_name="courserole",
            name="is_hidden_in_list",
            field=models.BooleanField(default=False, db_default=False, editable=False),
        ),
        migrations.AddField(
            model_name="courserole",
            name="list_position",
            field=models.PositiveIntegerField(blank=True, editable=False, null=True),
        ),
    ]
