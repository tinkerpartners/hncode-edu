import re
import time

from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.db import transaction
from django.utils import timezone
from django.utils.html import format_html
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters

from judge.models import AIKey
from llm_service import keys

# Seconds for one check of several keys: a web worker is stopped after 60.
CHECK_SECONDS = 30
PREFIXES = (("sk-or-", AIKey.OPENROUTER), ("sk-ant-", AIKey.ANTHROPIC))


class AIKeyForm(forms.ModelForm):
    new_key = forms.CharField(
        label="Khóa",
        required=False,
        strip=True,
        max_length=400,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "new-password",
                "spellcheck": "false",
                "size": 60,
            }
        ),
    )

    class Meta:
        model = AIKey
        fields = (
            "name",
            "provider",
            "for_quiz",
            "for_standardization",
            "for_other",
            "order",
            "is_active",
        )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields["new_key"]
        if self.instance.pk:
            field.label = "Thay bằng khóa mới"
            field.help_text = "Để trống nếu giữ khóa đang dùng."
        else:
            field.required = True
            field.help_text = (
                "Sau khi lưu, khóa được mã hóa và không xem hay sao chép lại được. "
                "Trang này chỉ hiện 3 ký tự đầu và 3 ký tự cuối."
            )

    def clean_new_key(self):
        # A secret does not show itself in an error report.
        text = keys.Secret(self.cleaned_data["new_key"])
        if not text:
            return ""
        # Never repeat the value in a message: it would show the key.
        if not re.fullmatch(r"[\x21-\x7e]{20,400}", text):
            raise forms.ValidationError(
                "Khóa phải dài ít nhất 20 ký tự, không có dấu cách hay ký tự lạ. "
                "Chép lại khóa từ trang của nhà cung cấp."
            )
        same = AIKey.objects.filter(fingerprint=AIKey.mark(text))
        other = same.exclude(pk=self.instance.pk).first()
        if other:
            raise forms.ValidationError(f"Khóa này đã có với tên “{other.name}”.")
        return text

    def clean(self):
        data = super().clean()
        text, provider = data.get("new_key"), data.get("provider")
        if not text and self.instance.pk and "provider" in self.changed_data:
            self.add_error("provider", "Đổi nhà cung cấp thì phải nhập khóa mới.")
        for prefix, owner in PREFIXES:
            if text and provider and text.startswith(prefix) and provider != owner:
                name = dict(AIKey.PROVIDERS)[owner]
                self.add_error("provider", f"Đây là khóa của {name}. Chọn lại.")
                break
        uses = [data.get(f"for_{use}") for use in ("quiz", "standardization", "other")]
        if not any(uses):
            self.add_error(None, "Chọn ít nhất một việc được dùng khóa này.")
        elif provider == AIKey.ANTHROPIC and (uses[0] or uses[2]):
            self.add_error(
                "provider", "Khóa Anthropic chỉ dùng được cho Chuẩn hóa bài tập."
            )
        return data


@admin.register(AIKey)
class AIKeyAdmin(admin.ModelAdmin):
    """Superusers put keys in; nobody can read them back."""

    form = AIKeyForm
    change_list_template = "admin/judge/aikey/change_list.html"
    list_display = (
        "name",
        "shown",
        "provider",
        "for_quiz",
        "for_standardization",
        "for_other",
        "order",
        "is_active",
        "state",
        "last_used_at",
    )
    list_editable = ("order", "is_active")
    readonly_fields = ("shown", "state", "last_used_at", "created_by", "created_at")
    actions = ("test_keys",)

    def get_fieldsets(self, request, obj=None):
        first = ["name", "provider", "new_key"]
        parts = [
            (None, {"fields": first[:2] + ["shown"] + first[2:] if obj else first}),
            ("Dùng cho", {"fields": ["for_quiz", "for_standardization", "for_other"]}),
            ("Cách dùng", {"fields": ["order", "is_active"]}),
        ]
        if obj:
            parts.append(
                (
                    "Tình trạng",
                    {"fields": ["state", "last_used_at", "created_by", "created_at"]},
                )
            )
        return parts

    # A key is money: page permissions given to staff do not open this page.
    def has_module_permission(self, request):
        return request.user.is_active and request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return self.has_module_permission(request)

    @method_decorator(sensitive_post_parameters("new_key"))
    def changeform_view(self, request, *args, **kwargs):
        return super().changeform_view(request, *args, **kwargs)

    @admin.display(description="khóa")
    def shown(self, obj):
        return format_html('<span style="white-space: nowrap">{}</span>', obj.masked)

    @admin.display(description="tình trạng")
    def state(self, obj):
        if obj.reveal() is None:
            return "Không đọc được, cần nhập lại khóa"
        if not obj.is_active:
            return "Đang tắt"
        if obj.last_error:
            text = AIKey.ERRORS.get(obj.last_error, "Lỗi")
            if obj.rest_until and obj.rest_until > timezone.now():
                text += ", tạm xếp sau"
            return text
        return "Dùng được" if obj.last_used_at else "Chưa dùng"

    def save_model(self, request, obj, form, change):
        text = form.cleaned_data.get("new_key")
        if text:
            obj.seal(text)
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)
        if text:
            transaction.on_commit(lambda: self._test(request, obj))

    def _test(self, request, obj, timeout=10):
        text = obj.reveal()
        if text is None:
            state, message = "credentials", "Không đọc được, cần nhập lại khóa."
        else:
            state, message = keys.check(obj.provider, text, timeout)
            if state in ("credentials", "billing"):
                keys.note(obj.pk, state)
            elif state == "ok":
                AIKey.objects.filter(pk=obj.pk).update(last_error="", rest_until=None)
        level = {
            "ok": messages.SUCCESS,
            "credentials": messages.ERROR,
            "billing": messages.ERROR,
        }
        self.message_user(
            request, f"{obj.name}: {message}", level.get(state, messages.WARNING)
        )

    @admin.action(description="Kiểm tra khóa đã chọn")
    def test_keys(self, request, queryset):
        deadline = time.monotonic() + CHECK_SECONDS
        skipped = []
        for obj in queryset:
            left = deadline - time.monotonic()
            if left < 2:
                skipped.append(obj.name)
            else:
                self._test(request, obj, min(10, left))
        if skipped:
            self.message_user(
                request,
                "Hết thời gian, chưa kiểm tra: " + ", ".join(skipped) + ".",
                messages.WARNING,
            )

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(
            request, {**(extra_context or {}), "coverage": coverage()}
        )


def coverage():
    """What each kind of work runs on now, in one line each."""
    from judge.utils import quiz_ai

    names = dict(AIKey.PROVIDERS)

    def line(use, providers, setting, needed):
        key = keys.saved(use, providers)
        if key is not None:
            found = [key.pk, *(k.pk for k in key.rest)]
            text = f"{len(found)} khóa {names[key.provider]}"
            if not AIKey.objects.filter(pk__in=found, last_error="").exists():
                return False, f"{text}, đang lỗi"
            return True, text
        if setting and getattr(settings, setting, None):
            return True, "khóa trong cấu hình máy chủ"
        return False, f"chưa có khóa, cần {needed}"

    quiz = line("quiz", ["openrouter"], "OPENROUTER_API_KEY", "khóa OpenRouter")
    if quiz[0] and not quiz_ai.enabled():
        quiz = (False, "có khóa nhưng đang tắt trong cấu hình (QUIZ_AI_ENABLED)")
    return [
        ("Quiz", *quiz),
        (
            "Chuẩn hóa bài tập",
            *line(
                "standardization",
                ["openrouter"],
                "OPENROUTER_API_KEY",
                "khóa OpenRouter",
            ),
        ),
        (
            "Tác vụ AI khác",
            *line(
                "other",
                ["poe", "openrouter"],
                "POE_API_KEY",
                "khóa OpenRouter hoặc Poe",
            ),
        ),
    ]
