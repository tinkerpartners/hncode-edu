from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("judge", "0310_quiz_paper_answer_files")]

    operations = [
        migrations.AlterField(
            model_name="contestviolationlog",
            name="action",
            field=models.CharField(
                choices=[
                    ("session_start", "Session started"),
                    ("returned", "Returned to fullscreen"),
                    ("fullscreen_exit", "Left fullscreen"),
                    ("focus_lost", "Switched tab or window"),
                    ("paste", "Paste blocked"),
                    ("copy", "Copy blocked"),
                    ("cut", "Cut blocked"),
                    ("context_menu", "Context menu blocked"),
                    ("blocked_key", "Blocked keyboard shortcut"),
                    ("navigate_away", "Tried to navigate away"),
                    ("grace_expired", "Grace period expired"),
                    ("strict_gap", "Monitoring gap"),
                    ("ip_change", "IP address changed"),
                    ("auto_ban", "Automatically disqualified"),
                    ("admin_unban", "Unbanned by an administrator"),
                    ("session_end", "Session ended"),
                    ("auto_lock", "Locked out automatically"),
                    ("admin_unlock", "Unlocked by an administrator"),
                    (
                        "admin_reset_counter",
                        "Violation counter reset by an administrator",
                    ),
                    (
                        "admin_reset_session",
                        "Proctored session reset by an administrator",
                    ),
                ],
                max_length=32,
                verbose_name="action",
            ),
        ),
    ]
