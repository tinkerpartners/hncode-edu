"""AI provider keys entered in the admin site.

A key goes in and never comes out: the row holds it encrypted, together with
its first and last three characters for people to tell keys apart.
"""

import base64

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import models
from django.utils.crypto import salted_hmac

from llm_service.keys import Secret

__all__ = ["AIKey"]


def _digest(purpose, value=""):
    secret = getattr(settings, "AI_KEY_SECRET", None) or settings.SECRET_KEY
    return salted_hmac(
        f"judge.AIKey.{purpose}", value, secret=secret, algorithm="sha256"
    )


def _box():
    return Fernet(base64.urlsafe_b64encode(_digest("seal").digest()))


class AIKey(models.Model):
    OPENROUTER, POE, ANTHROPIC = "openrouter", "poe", "anthropic"
    PROVIDERS = (
        (OPENROUTER, "OpenRouter"),
        (POE, "Poe"),
        (ANTHROPIC, "Anthropic"),
    )
    ERRORS = {
        "credentials": "Bị nhà cung cấp từ chối",
        "billing": "Hết tiền hoặc hết hạn mức",
        "quota": "Đang bị giới hạn yêu cầu",
    }

    name = models.CharField("tên gợi nhớ", max_length=80)
    provider = models.CharField(
        "nhà cung cấp", max_length=20, choices=PROVIDERS, default=OPENROUTER
    )
    sealed = models.TextField(editable=False)
    head = models.CharField(max_length=3, editable=False)
    tail = models.CharField(max_length=3, editable=False)
    fingerprint = models.CharField(max_length=64, unique=True, editable=False)
    # Off by default: saving a key must not switch on or move other work.
    for_quiz = models.BooleanField(
        "Quiz",
        default=False,
        help_text="Đánh dấu là phần Quiz cũ (nhập đề, trợ giúp câu hỏi) dùng khóa này ngay. AI của Quiz nhiều phần còn cần QUIZ_AI_ENABLED = None hoặc True trên máy chủ.",
    )
    for_standardization = models.BooleanField(
        "Chuẩn hóa bài tập",
        default=True,
        help_text="Đánh dấu là chuẩn hóa bài tập dùng khóa này thay cho khóa cùng loại trong cấu hình máy chủ.",
    )
    for_other = models.BooleanField(
        "Tác vụ AI khác",
        default=False,
        help_text="Sửa đề Markdown, gắn thẻ, lời giải, trợ lý ra đề, rà soát bài. Đánh dấu là các việc này dùng khóa này thay cho POE_API_KEY; với khóa OpenRouter thì đổi cả mô hình (SITE_AI_OPENROUTER_MODEL).",
    )
    order = models.PositiveSmallIntegerField(
        "thứ tự",
        default=1,
        help_text="Số nhỏ dùng trước. Khóa bị từ chối hoặc hết hạn mức thì chuyển sang khóa sau của cùng nhà cung cấp ngay trong lượt đó; khóa của nhà cung cấp khác được dùng từ lượt sau.",
    )
    is_active = models.BooleanField("đang bật", default=True)
    last_error = models.CharField(max_length=20, blank=True, editable=False)
    rest_until = models.DateTimeField(null=True, editable=False)
    last_used_at = models.DateTimeField("dùng lần cuối", null=True, editable=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="người thêm",
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
        editable=False,
    )
    created_at = models.DateTimeField("ngày thêm", auto_now_add=True)

    class Meta:
        ordering = ["order", "pk"]
        verbose_name = "khóa AI"
        verbose_name_plural = "khóa AI"

    def __str__(self):
        return f"{self.name} ({self.masked})"

    @property
    def masked(self):
        return f"{self.head}••••••••{self.tail}"

    @staticmethod
    def mark(text):
        return _digest("mark", text).hexdigest()

    def seal(self, text):
        self.sealed = _box().encrypt(text.encode()).decode()
        self.head, self.tail = text[:3], text[-3:]
        self.fingerprint = self.mark(text)
        self.last_error, self.rest_until = "", None

    def reveal(self):
        """The key for a request to the provider, or None if it cannot be read."""
        try:
            return Secret(_box().decrypt(self.sealed.encode()).decode())
        except (InvalidToken, ValueError):
            return None
