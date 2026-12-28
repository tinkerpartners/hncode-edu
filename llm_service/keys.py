"""Which AI key a task uses.

Keys come from the admin page "Khóa AI" (``judge.AIKey``), in the order set
there. The key in the settings or the environment is used only while no active
key on that page serves the task. When a key is refused or out of credit, the
next one takes over within the same request.
"""

import logging
from datetime import timedelta

logger = logging.getLogger(__name__)

# A key that just failed goes to the back of the queue for this long.
REST = {"credentials": timedelta(minutes=10), "billing": timedelta(minutes=10)}
SHORT_REST = timedelta(minutes=1)


class Secret(str):
    """A key as text that hides itself in logs and tracebacks."""

    provider = ""
    pk = None
    rest = ()  # keys to try after this one

    def __repr__(self):
        return "'***'"


def _chain(secrets):
    for position, secret in enumerate(secrets):
        secret.rest = tuple(secrets[position + 1 :])
    return secrets[0] if secrets else None


def saved(use, providers):
    """First active key from the admin page for ``use``, followed by the others."""
    from django.apps import apps
    from django.db import DatabaseError
    from django.utils import timezone

    if not apps.ready:
        return None
    from judge.models import AIKey

    try:
        rows = list(
            AIKey.objects.filter(
                is_active=True, provider__in=providers, **{f"for_{use}": True}
            )
        )
    except DatabaseError:  # e.g. before the migration has run
        logger.warning("AI keys could not be read from the database")
        return None
    now = timezone.now()
    rows.sort(key=lambda k: (bool(k.rest_until and k.rest_until > now), k.order, k.pk))
    found = []
    for row in rows:
        text = row.reveal()
        # A model name and an upload belong to one provider: never mix them.
        if text and (not found or found[0].provider == row.provider):
            secret = Secret(text)
            secret.provider, secret.pk = row.provider, row.pk
            found.append(secret)
    return _chain(found)


def refused_here(error):
    """The provider turned the model or the place down, whatever the key."""
    detail = str(getattr(error, "detail", "") or "").lower()
    return any(word in detail for word in ("region", "country", "relayed"))


def failed(secret, error):
    """Note why ``secret`` did not work. Returns the next key, or None.

    ``error`` is a code or an ``LLMProviderError``. Only faults of the key
    count; a model that is not offered here fails with every key.
    """
    code = getattr(error, "code", error)
    detail = str(getattr(error, "detail", "") or "")
    if code not in ("credentials", "quota") or getattr(secret, "pk", None) is None:
        return None
    if refused_here(error):
        return None
    note(secret.pk, detail if detail == "billing" else code)
    return secret.rest[0] if secret.rest else None


def note(pk, code):
    from django.utils import timezone

    from judge.models import AIKey

    AIKey.objects.filter(pk=pk).update(
        last_error=code, rest_until=timezone.now() + REST.get(code, SHORT_REST)
    )


def worked(secret):
    pk = getattr(secret, "pk", None)
    if pk is None:
        return
    from django.db.models import Q
    from django.utils import timezone

    from judge.models import AIKey

    now = timezone.now()
    AIKey.objects.filter(pk=pk).filter(
        ~Q(last_error="")
        | Q(last_used_at=None)
        | Q(last_used_at__lt=now - timedelta(minutes=1))
    ).update(last_error="", rest_until=None, last_used_at=now)


def check(provider, text, timeout=10):
    """Ask the provider about a key without running a model.

    Returns ``(state, message)``; state is "ok", "credentials", "billing" or
    "unknown". Connecting and reading get half of ``timeout`` each.
    """
    import requests
    from django.conf import settings

    from llm_service.providers.openrouter import DEFAULT_BASE_URL

    # The address the requests go to: a proxy has its own keys.
    openrouter = (
        getattr(settings, "STANDARDIZATION_OPENROUTER_BASE_URL", None)
        or DEFAULT_BASE_URL
    ).rstrip("/")
    url, headers = {
        "openrouter": (
            f"{openrouter}/key",
            {"Authorization": f"Bearer {text}"},
        ),
        "poe": (
            "https://api.poe.com/usage/current_balance",
            {"Authorization": f"Bearer {text}"},
        ),
        "anthropic": (
            "https://api.anthropic.com/v1/models",
            {"x-api-key": str(text), "anthropic-version": "2023-06-01"},
        ),
    }[provider]
    try:
        reply = requests.get(
            url,
            headers=headers,
            timeout=(timeout / 2, timeout / 2),
            allow_redirects=False,
        )
        body = reply.json()
    except (requests.RequestException, ValueError):
        return "unknown", "Chưa kiểm được khóa: nhà cung cấp chưa trả lời."
    if reply.status_code == 401:
        return "credentials", "Nhà cung cấp từ chối khóa này."
    if reply.status_code != 200 or not isinstance(body, dict):
        return "unknown", f"Chưa kiểm được khóa (mã {reply.status_code})."
    if provider == "openrouter":
        left = (body.get("data") or {}).get("limit_remaining")
        if isinstance(left, (int, float)):
            if left <= 0:
                return "billing", "Khóa đã hết hạn mức chi tiêu."
            amount = f"{left:.2f}".replace(".", ",")
            return "ok", f"Khóa dùng được, còn {amount} USD trong hạn mức của khóa."
    if provider == "poe" and isinstance(
        body.get("current_point_balance"), (int, float)
    ):
        if body["current_point_balance"] <= 0:
            return "billing", "Khóa đã hết điểm."
        points = f"{body['current_point_balance']:,.0f}".replace(",", ".")
        return "ok", f"Khóa dùng được, còn {points} điểm."
    return "ok", "Khóa dùng được."
