from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("judge", "0306_course_order"),
    ]

    operations = [
        migrations.AddField(
            model_name="profile",
            name="lock_display_name",
            field=models.BooleanField(
                default=False,
                help_text="If set, the user cannot change their own full name.",
                verbose_name="lock display name",
            ),
        ),
    ]
