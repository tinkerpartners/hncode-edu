"""Chat, files and tools over OpenRouter for tasks written for Poe.

``LLMService`` calls this when its key is an OpenRouter key. Messages keep the
Poe types; a file travels inside the message as a data link.
"""

import base64
import json
import logging
import mimetypes
import re
import time
from datetime import timedelta
from decimal import Decimal

import fastapi_poe as fp
import requests
from django.conf import settings

from llm_service.providers.base import LLMProviderError
from llm_service.providers.openrouter import (
    RETRY_STATUSES,
    OpenRouterProvider,
    _error_of,
    _safe_json,
    _status_of,
    cost_from,
    map_status,
    usage_from,
)

logger = logging.getLogger(__name__)

MAX_TOKENS = 16000  # thinking included; see SITE_AI_OPENROUTER_MAX_TOKENS
MAX_TOOL_ROUNDS = 6
MAX_FILE = 20 * 1024 * 1024
STEP = "site_ai"


def model_name():
    """One model serves these tasks; Poe bot names mean nothing here."""
    return getattr(settings, "SITE_AI_OPENROUTER_MODEL", None) or getattr(
        settings, "QUIZ_AI_MODEL", "openai/gpt-6-luna"
    )


def attachment(raw, name):
    """A file as a data link, or None when a model could not read it."""
    kind = mimetypes.guess_type(name)[0] or ""
    if name.lower().endswith(".md"):
        kind = "text/markdown"
    if len(raw) > MAX_FILE or not (
        kind.startswith(("image/", "text/")) or kind == "application/pdf"
    ):
        logger.warning("a file could not be attached for OpenRouter (%s)", kind)
        return None
    data = base64.b64encode(raw).decode()
    return fp.Attachment(url=f"data:{kind};base64,{data}", content_type=kind, name=name)


def _file_part(item):
    kind = item.content_type or ""
    if kind.startswith("image/"):
        return {"type": "image_url", "image_url": {"url": item.url}}
    if kind.startswith("text/") and item.url.startswith("data:"):
        text = base64.b64decode(item.url.split(",", 1)[1]).decode("utf-8", "replace")
        return {"type": "text", "text": f"[{item.name}]\n{text}"}
    return {"type": "file", "file": {"filename": item.name, "file_data": item.url}}


def _message(message):
    role = "assistant" if message.role == "bot" else message.role
    if not message.attachments:
        return {"role": role, "content": message.content}
    parts = [{"type": "text", "text": message.content}]
    return {
        "role": role,
        "content": parts + [_file_part(a) for a in message.attachments],
    }


def _record(model, data):
    """Keep the cost with the other AI calls; never fail the task for it."""
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return
    try:
        from judge.models import LLMUsageLedger

        LLMUsageLedger.objects.create(
            provider="openrouter",
            model=str(data.get("model") or model)[:120],
            step=STEP,
            request_id=str(data.get("id") or "")[:120],
            cost_usd=cost_from(usage),
            **usage_from(usage).as_ledger_fields(),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("AI usage was not recorded (%s)", type(exc).__name__)


def _over_budget():
    """Whether these tasks have used up SITE_AI_USD_PER_DAY (None: no cap)."""
    cap = getattr(settings, "SITE_AI_USD_PER_DAY", 5)
    if cap is None:
        return False
    from django.db.models import Sum
    from django.utils import timezone

    from judge.models import LLMUsageLedger

    spent = LLMUsageLedger.objects.filter(
        step=STEP, created_at__gte=timezone.now() - timedelta(days=1)
    ).aggregate(total=Sum("cost_usd"))["total"]
    return (spent or 0) >= Decimal(str(cap))


def _open(provider, body, deadline):
    for last in (False, True):
        left = deadline - time.monotonic()
        if left <= 0:
            raise LLMProviderError("timeout")
        try:
            reply = provider.session.post(
                provider.url,
                json=body,
                headers=provider._headers(),
                stream=True,
                timeout=(min(15, left), min(120, left)),
            )
        except requests.RequestException as exc:
            slow = isinstance(exc, (requests.Timeout, requests.ConnectionError))
            error, again = LLMProviderError("timeout" if slow else "provider"), slow
        else:
            if reply.status_code < 400:
                return reply
            error = map_status(reply.status_code, _safe_json(reply))
            reply.close()
            # Another saved key is a better answer to a rate limit than waiting.
            again = reply.status_code in RETRY_STATUSES and not (
                reply.status_code == 429 and getattr(provider.api_key, "rest", ())
            )
        if last or not again:
            raise error
        time.sleep(1)


def _stream(provider, body, deadline, on_partial):
    """One answer: (text, tool calls)."""
    text, calls, finish, done = "", {}, "", False
    try:
        with _open(provider, body, deadline) as reply:
            for line in reply.iter_lines():
                if time.monotonic() > deadline:
                    raise LLMProviderError("timeout")
                if not line.startswith(b"data:"):
                    continue
                line = line[5:].strip()
                if line == b"[DONE]":
                    done = True
                    break
                try:
                    data = json.loads(line)
                except ValueError:
                    raise LLMProviderError("provider", "bad json") from None
                if data.get("usage"):
                    _record(body["model"], data)
                if _error_of(data):
                    raise map_status(_status_of(_error_of(data), 502), data)
                for choice in data.get("choices") or []:
                    finish = choice.get("finish_reason") or finish
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        text += delta["content"]
                        if on_partial:
                            on_partial(text)
                    for part in delta.get("tool_calls") or []:
                        call = calls.setdefault(
                            part.get("index", 0),
                            {"id": "", "name": "", "arguments": ""},
                        )
                        function = part.get("function") or {}
                        call["id"] = part.get("id") or call["id"]
                        call["name"] = function.get("name") or call["name"]
                        call["arguments"] += function.get("arguments") or ""
    except requests.RequestException:
        raise LLMProviderError("timeout", "connection") from None
    if finish == "content_filter":
        raise LLMProviderError("refusal")
    if finish == "length":
        # Half an answer would be saved as if it were the whole one.
        raise LLMProviderError("truncated")
    if not finish and not done:
        # The connection closed early, without an error of its own.
        raise LLMProviderError("provider", "stream ended early")
    if finish == "error":
        raise LLMProviderError("provider")
    return text, [calls[i] for i in sorted(calls)]


def _run_tool(executables, call):
    from asgiref.sync import async_to_sync

    run = executables.get(call["name"])
    if run is None:
        return "Unknown tool."
    try:
        values = json.loads(call["arguments"] or "{}")
        return str(async_to_sync(run)(**values))
    except Exception as exc:  # noqa: BLE001 - the model is told and may go on
        logger.warning("AI tool %s failed (%s)", call["name"], type(exc).__name__)
        return "The tool failed."


def answer(api_key, messages, *, tools, executables, deadline, on_partial):
    if _over_budget():
        # Not "quota": no key is at fault, and another one would not help.
        raise LLMProviderError("budget")
    provider = OpenRouterProvider(api_key=api_key)
    body = {
        "model": model_name(),
        "messages": [_message(m) for m in messages],
        "max_tokens": getattr(settings, "SITE_AI_OPENROUTER_MAX_TOKENS", MAX_TOKENS),
        "reasoning": {"effort": "medium", "exclude": True},
        "stream": True,
        "usage": {"include": True},
    }
    known = {run.__name__: run for run in executables or []}
    if tools and known:
        body["tools"] = [tool.model_dump(exclude_none=True) for tool in tools]
    for left in range(MAX_TOOL_ROUNDS, -1, -1):
        if "tools" in body and not left:
            body["tool_choice"] = "none"
        text, calls = _stream(provider, body, deadline, on_partial)
        if not calls or not left:
            break
        body["messages"].append(
            {
                "role": "assistant",
                "content": text or None,
                "tool_calls": [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": c["arguments"] or "{}",
                        },
                    }
                    for c in calls
                ],
            }
        )
        body["messages"] += [
            {"role": "tool", "tool_call_id": c["id"], "content": _run_tool(known, c)}
            for c in calls
        ]
    # Some models still print their thoughts in the answer.
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    if not text:
        raise LLMProviderError("provider", "empty response")
    return text
