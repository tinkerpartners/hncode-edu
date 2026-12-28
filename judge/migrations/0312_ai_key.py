import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("judge", "0311_strict_counter_reset_event"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="AIKey",
            fields=[
                (
                    "id",
                    models.AutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("name", models.CharField(max_length=80, verbose_name="tên gợi nhớ")),
                (
                    "provider",
                    models.CharField(
                        choices=[
                            ("openrouter", "OpenRouter"),
                            ("poe", "Poe"),
                            ("anthropic", "Anthropic"),
                        ],
                        default="openrouter",
                        max_length=20,
                        verbose_name="nhà cung cấp",
                    ),
                ),
                ("sealed", models.TextField(editable=False)),
                ("head", models.CharField(editable=False, max_length=3)),
                ("tail", models.CharField(editable=False, max_length=3)),
                (
                    "fingerprint",
                    models.CharField(editable=False, max_length=64, unique=True),
                ),
                (
                    "for_quiz",
                    models.BooleanField(
                        default=False,
                        help_text="Đánh dấu là phần Quiz cũ (nhập đề, trợ giúp câu hỏi) dùng khóa này ngay. AI của Quiz nhiều phần còn cần QUIZ_AI_ENABLED = None hoặc True trên máy chủ.",
                        verbose_name="Quiz",
                    ),
                ),
                (
                    "for_standardization",
                    models.BooleanField(
                        default=True,
                        help_text="Đánh dấu là chuẩn hóa bài tập dùng khóa này thay cho khóa cùng loại trong cấu hình máy chủ.",
                        verbose_name="Chuẩn hóa bài tập",
                    ),
                ),
                (
                    "for_other",
                    models.BooleanField(
                        default=False,
                        help_text="Sửa đề Markdown, gắn thẻ, lời giải, trợ lý ra đề, rà soát bài. Đánh dấu là các việc này dùng khóa này thay cho POE_API_KEY; với khóa OpenRouter thì đổi cả mô hình (SITE_AI_OPENROUTER_MODEL).",
                        verbose_name="Tác vụ AI khác",
                    ),
                ),
                (
                    "order",
                    models.PositiveSmallIntegerField(
                        default=1,
                        help_text="Số nhỏ dùng trước. Khóa bị từ chối hoặc hết hạn mức thì chuyển sang khóa sau của cùng nhà cung cấp ngay trong lượt đó; khóa của nhà cung cấp khác được dùng từ lượt sau.",
                        verbose_name="thứ tự",
                    ),
                ),
                (
                    "is_active",
                    models.BooleanField(default=True, verbose_name="đang bật"),
                ),
                (
                    "last_error",
                    models.CharField(blank=True, editable=False, max_length=20),
                ),
                ("rest_until", models.DateTimeField(editable=False, null=True)),
                (
                    "last_used_at",
                    models.DateTimeField(
                        editable=False, null=True, verbose_name="dùng lần cuối"
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(auto_now_add=True, verbose_name="ngày thêm"),
                ),
                (
                    "created_by",
                    models.ForeignKey(
                        editable=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="người thêm",
                    ),
                ),
            ],
            options={
                "verbose_name": "khóa AI",
                "verbose_name_plural": "khóa AI",
                "ordering": ["order", "pk"],
            },
        ),
    ]
