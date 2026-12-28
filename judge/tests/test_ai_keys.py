"""Keys entered in the admin site: hidden, shared by task, replaced on failure."""

import copy
import json
import os
import tempfile
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

import fastapi_poe as fp
import httpx
import requests
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission
from django.core import serializers
from django.test import TestCase, override_settings
from django.urls import reverse
from fastapi_poe.client import AttachmentUploadError

from judge.admin.ai_key import AIKeyAdmin, AIKeyForm
from judge.models import AIKey, LLMUsageLedger, Problem, ProblemGroup
from judge.tasks.quiz_import import quiz_import_task
from judge.tests.test_grades_live_refresh import make_profile
from judge.utils import quiz_ai
from llm_service import keys, openrouter_chat
from llm_service.config import LLMConfig, get_config
from llm_service.llm_api import LLMService, PoeRequestError
from llm_service.providers import LLMProviderError, LLMRequest, get_provider

ONE = "sk-or-v1-" + "a1" * 20 + "xyz"
TWO = "sk-or-v1-" + "b2" * 20 + "uvw"
POE = "poe-" + "c3" * 16
REQUEST = LLMRequest(system="s", user="u")


def add(text, name="Khóa", **values):
    key = AIKey(name=name, **{"for_quiz": True, "for_other": True, **values})
    key.seal(text)
    key.save()
    return key


class Reply:
    """What ``requests`` returns, plain or as a stream of events."""

    def __init__(self, status=200, body=None, events=(), done=True):
        self.status_code, self.body, self.events = status, body, events
        self.done = done
        self.headers = {}

    def json(self):
        return self.body

    def iter_lines(self):
        yield b": OPENROUTER PROCESSING"
        for event in self.events:
            yield b"data: " + json.dumps(event).encode()
        if self.done:
            yield b"data: [DONE]"

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass


class Session:
    def __init__(self, *replies):
        self.replies, self.sent, self.keys = list(replies), [], []

    def post(self, url, *, json, headers, **_):
        self.sent.append(copy.deepcopy(json))
        self.keys.append(headers["Authorization"].removeprefix("Bearer "))
        return self.replies.pop(0)

    def patch(self):
        return patch("requests.Session", return_value=self)


def refused(status, message="no"):
    return Reply(status, {"error": {"code": status, "message": message}})


def said(text, **choice):
    return {"choices": [{"delta": {"content": text}, **choice}]}


ANSWER = {"id": "r1", "model": "m", "choices": [{"message": {"content": "{}"}}]}


@override_settings(OPENROUTER_API_KEY=None, POE_API_KEY=None, ANTHROPIC_API_KEY=None)
class KeyCase(TestCase):
    def setUp(self):
        config = patch("llm_service.config._config", None)
        config.start()
        self.addCleanup(config.stop)
        env = patch.dict("os.environ", {})
        env.start()
        self.addCleanup(env.stop)
        for name in ("POE_API_KEY", "API_KEY", "QUIZ_AI_ENABLED"):
            os.environ.pop(name, None)


class StoredKeyTest(KeyCase):
    def test_row_never_holds_the_key(self):
        key = add(ONE)
        dump = serializers.serialize("json", AIKey.objects.all())
        self.assertNotIn(ONE, dump)
        self.assertNotIn(ONE[4:-4], dump)
        self.assertEqual(key.masked, "sk-••••••••xyz")
        self.assertEqual(AIKey.objects.get().reveal(), ONE)

    def test_key_of_another_secret_is_skipped(self):
        add(ONE)
        with override_settings(SECRET_KEY="another secret"):
            self.assertIsNone(AIKey.objects.get().reveal())
            self.assertIsNone(keys.saved("quiz", ["openrouter"]))

    def test_text_hides_itself_in_logs(self):
        add(ONE)
        secret = keys.saved("quiz", ["openrouter"])
        self.assertEqual(secret, ONE)
        self.assertNotIn(ONE, repr([secret, AIKey.objects.get().reveal()]))
        data = {"name": "a", "provider": "openrouter", "order": 1, "for_quiz": "on"}
        form = AIKeyForm({**data, "new_key": TWO})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["new_key"], TWO)
        self.assertNotIn(TWO, repr(form.cleaned_data))

    def test_only_ticked_active_keys_serve_a_task(self):
        add(ONE, for_quiz=False)
        add(TWO, is_active=False)
        self.assertIsNone(keys.saved("quiz", ["openrouter"]))
        self.assertEqual(keys.saved("other", ["openrouter"]), ONE)

    def test_new_key_moves_no_other_work(self):
        key = AIKey(name="a")
        key.seal(ONE)
        key.save()
        self.assertIsNone(keys.saved("quiz", ["openrouter"]))
        self.assertIsNone(keys.saved("other", ["openrouter"]))
        self.assertEqual(keys.saved("standardization", ["openrouter"]), ONE)
        form = AIKeyForm()
        self.assertFalse(form["for_quiz"].value() or form["for_other"].value())

    def test_order_then_failed_keys_last(self):
        first, second = add(ONE, order=2), add(TWO, order=1)
        chain = keys.saved("quiz", ["openrouter"])
        self.assertEqual([chain, *chain.rest], [TWO, ONE])
        keys.note(second.pk, "billing")
        chain = keys.saved("quiz", ["openrouter"])
        self.assertEqual([chain, *chain.rest], [ONE, TWO])


class ProviderTest(KeyCase):
    def test_next_key_takes_over_and_state_is_kept(self):
        first, second = add(ONE, order=1), add(TWO, order=2)
        for status, code in ((401, "credentials"), (402, "billing"), (429, "quota")):
            with self.subTest(status=status):
                AIKey.objects.update(rest_until=None, last_error="")
                session = Session(refused(status), Reply(body=ANSWER))
                with session.patch():
                    get_provider("openrouter", use="quiz").complete(REQUEST)
                self.assertEqual(session.keys, [ONE, TWO])
                first.refresh_from_db()
                second.refresh_from_db()
                self.assertEqual(first.last_error, code)
                self.assertEqual(second.last_error, "")
                self.assertIsNotNone(second.last_used_at)

    def test_region_block_does_not_blame_the_key(self):
        key = add(ONE)
        add(TWO)
        session = Session(refused(403, "This model is not available in your region"))
        with session.patch(), self.assertRaises(LLMProviderError):
            get_provider("openrouter", use="quiz").complete(REQUEST)
        key.refresh_from_db()
        self.assertEqual((len(session.keys), key.last_error), (1, ""))

    def test_error_inside_a_good_status(self):
        first = add(ONE)
        add(TWO)
        body = {"error": {"code": 402, "message": "no"}}
        session = Session(Reply(body=body), Reply(body=ANSWER))
        with session.patch():
            get_provider("openrouter", use="quiz").complete(REQUEST)
        self.assertEqual(session.keys, [ONE, TWO])
        first.refresh_from_db()
        self.assertEqual((first.last_error, first.last_used_at), ("billing", None))

    def test_paid_error_is_reported_and_not_bought_again(self):
        add(ONE)
        add(TWO)
        usage = {"prompt_tokens": 5, "completion_tokens": 2, "cost": 0.01}
        body = {"error": {"code": 429, "message": "no"}, "usage": usage}
        session = Session(Reply(body=body))
        with session.patch(), self.assertRaises(LLMProviderError) as caught:
            get_provider("openrouter", use="quiz").complete(REQUEST)
        self.assertEqual(session.keys, [ONE])
        self.assertEqual(caught.exception.usage_response.cost_usd, Decimal("0.01"))

    def test_keys_share_one_deadline(self):
        add(ONE)
        add(TWO)
        now, waits = [0.0], []

        def post(url, *, timeout, **_):
            waits.append(timeout)
            now[0] += timeout
            if len(waits) == 3:
                return refused(429)
            raise requests.Timeout

        clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda _: None)
        provider = get_provider("openrouter", use="quiz")
        provider.timeout = 90
        provider._session = SimpleNamespace(post=post)
        with patch("llm_service.providers.openrouter.time", clock), patch(
            "llm_service.providers.openrouter._sleep"
        ), self.assertRaises(LLMProviderError):
            provider.complete(REQUEST)
        # What one key may take: three tries and two waits of 30 seconds.
        self.assertEqual(waits, [90, 90, 90, 60])

    def test_all_keys_refused(self):
        add(ONE)
        add(TWO)
        session = Session(refused(401), refused(401))
        with session.patch(), self.assertRaises(LLMProviderError) as caught:
            get_provider("openrouter").complete(REQUEST)
        self.assertEqual(caught.exception.code, "credentials")

    def test_admin_key_wins_over_the_settings(self):
        with override_settings(OPENROUTER_API_KEY="env"):
            self.assertEqual(get_provider("openrouter").api_key, "env")
            add(ONE, for_standardization=False)
            self.assertEqual(get_provider("openrouter").api_key, "env")
            self.assertEqual(get_provider("openrouter", use="quiz").api_key, ONE)

    def test_anthropic_batch_is_read_with_the_key_that_sent_it(self):
        for text in ("sk-ant-" + "d" * 30, "sk-ant-" + "e" * 30):
            add(text, provider="anthropic")
        used = []

        def client(api_key, **_):
            def retrieve(batch_id):
                used.append(api_key[7])
                if api_key[7] == "d":
                    raise LookupError("not found")
                return SimpleNamespace(processing_status="ended", request_counts=None)

            batches = SimpleNamespace(retrieve=retrieve)
            made = SimpleNamespace(messages=SimpleNamespace(batches=batches))
            made.with_options = lambda **_: made
            return made

        with patch(
            "llm_service.providers.anthropic_api._sdk",
            return_value=SimpleNamespace(Anthropic=client),
        ), patch(
            "llm_service.providers.anthropic_api.map_exception",
            return_value=LLMProviderError("provider"),
        ):
            self.assertTrue(get_provider("anthropic").poll_batch("b").ended)
        self.assertEqual(used, ["d", "e"])

    def test_quiz_turns_on_with_a_key(self):
        with override_settings(QUIZ_AI_ENABLED=None):
            self.assertFalse(quiz_ai.enabled())
            add(ONE)
            self.assertTrue(quiz_ai.enabled())
        with override_settings(QUIZ_AI_ENABLED=False):
            self.assertFalse(quiz_ai.enabled())


class OtherTasksTest(KeyCase):
    def service(self, **options):
        return LLMService(get_config().api_key, "Gemini-3-Flash", **options)

    def test_new_key_counts_at_once(self):
        self.assertIsNone(get_config(require_key=False).api_key)
        key = add(ONE)
        self.assertEqual(get_config().api_key, ONE)
        key.is_active = False
        key.save()
        with self.assertRaises(ValueError):
            get_config()

    @override_settings(SITE_AI_OPENROUTER_MODEL="lab/model")
    def test_assistant_offers_the_model_it_uses(self):
        self.assertGreater(len(LLMConfig().get_chatbot_supported_models()), 1)
        add(ONE)
        config = get_config()
        self.assertEqual(config.get_chatbot_default_model(), "lab/model")
        self.assertEqual(config.get_context_tokens("lab/model"), 128_000)

    def test_poe_moves_to_the_next_key(self):
        add(POE + "1", provider="poe")
        add(POE + "2", provider="poe")
        used = []

        def respond(api_key, **_):
            used.append(str(api_key)[-1])
            if used[-1] == "1":
                request = httpx.Request("POST", "https://api.poe.com")
                raise httpx.HTTPStatusError(
                    "x", request=request, response=httpx.Response(402, request=request)
                )
            return [fp.PartialResponse(text="xong")]

        with patch("fastapi_poe.get_bot_response_sync", side_effect=respond):
            self.assertEqual(self.service(timeout=0).call_llm("hỏi"), "xong")
        self.assertEqual(used, ["1", "2"])

    def test_poe_upload_moves_to_the_next_key(self):
        first = add(POE + "1", provider="poe")
        add(POE + "2", provider="poe")
        done = fp.Attachment(url="https://x", content_type="image/png", name="a.png")

        def upload(api_key, **_):
            if api_key[-1] == "1":
                raise AttachmentUploadError("402 Payment Required: no")
            return done

        with patch("fastapi_poe.upload_file_sync", side_effect=upload):
            self.assertEqual(self.service().attach(b"x", "a.png"), done)
        first.refresh_from_db()
        self.assertEqual(first.last_error, "billing")

    def test_daily_cap_does_not_blame_the_key(self):
        key = add(ONE)
        add(TWO)
        LLMUsageLedger.objects.create(
            provider="openrouter", model="m", step="site_ai", cost_usd=Decimal("2")
        )
        with override_settings(SITE_AI_USD_PER_DAY=2), Session().patch():
            with self.assertRaises(PoeRequestError) as caught:
                self.service(raise_provider_errors=True).call_llm("hỏi")
        self.assertEqual(caught.exception.code, "budget")
        key.refresh_from_db()
        self.assertEqual(key.last_error, "")
        with override_settings(SITE_AI_USD_PER_DAY=None):
            with Session(Reply(events=[said("được")])).patch():
                self.assertEqual(self.service().call_llm("hỏi"), "được")

    def test_word_file_with_pictures_is_refused(self):
        add(ONE)

        def read(raw, save_image):
            return f"Câu 1 ![Hình]({save_image(b'x')})", []

        with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as file:
            file.write(b"PK")
        with patch("judge.tasks.quiz_import.read_docx", side_effect=read):
            result = quiz_import_task.run(file.name, 1)
        self.assertFalse(result["success"])
        self.assertIn("PDF", result["error"])

    def test_text_and_picture_over_openrouter(self):
        add(ONE)
        service = self.service()
        picture = service.attach(b"\x89PNG", "hinh.png")
        note = service.attach("ghi chú".encode(), "a.md")
        self.assertIsNone(service.attach(b"PK", "a.zip"))
        usage = {"usage": {"prompt_tokens": 5, "completion_tokens": 2, "cost": 0.01}}
        session = Session(
            Reply(events=[said("Chào "), said("bạn"), {"choices": [], **usage}])
        )
        with session.patch():
            text = service.call_llm("hỏi", "luật", attachments=[picture, note])
        self.assertEqual(text, "Chào bạn")
        system, user = session.sent[0]["messages"]
        self.assertEqual(system, {"role": "system", "content": "luật"})
        self.assertEqual(
            [p["type"] for p in user["content"]], ["text", "image_url", "text"]
        )
        self.assertIn("ghi chú", user["content"][2]["text"])
        row = LLMUsageLedger.objects.get()
        self.assertEqual((row.step, float(row.cost_usd)), ("site_ai", 0.01))

    def test_assistant_uses_tools(self):
        add(ONE)

        async def get_limit(unit):
            return f"1 {unit}"

        def part(**function):
            return {"choices": [{"delta": {"tool_calls": [{"index": 0, **function}]}}]}

        session = Session(
            Reply(
                events=[
                    part(id="t1", function={"name": "get_limit", "arguments": '{"un'}),
                    part(function={"arguments": 'it": "giây"}'}),
                ]
            ),
            Reply(events=[said("Giới hạn 1 giây")]),
        )
        tool = fp.ToolDefinition(
            type="function",
            function={
                "name": "get_limit",
                "description": "d",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        )
        seen = []
        with session.patch():
            text = self.service().call_llm_with_history(
                [
                    {"role": "user", "content": "a"},
                    {"role": "assistant", "content": "b"},
                ],
                "Giới hạn?",
                tools=[tool],
                tool_executables=[get_limit],
                on_partial=seen.append,
            )
        self.assertEqual((text, seen), ("Giới hạn 1 giây", ["Giới hạn 1 giây"]))
        sent = session.sent[1]["messages"]
        self.assertEqual([m["role"] for m in sent[:3]], ["user", "assistant", "user"])
        self.assertEqual(
            sent[-1], {"role": "tool", "tool_call_id": "t1", "content": "1 giây"}
        )

    def test_errors_over_openrouter(self):
        add(ONE)
        cut = Reply(events=[said("nửa", finish_reason="length")])
        blocked = refused(403, "not available in your region")
        dropped = Reply(events=[said("nửa")], done=False)
        cases = ((cut, "truncated"), (blocked, "model"), (dropped, "provider"))
        for reply, code in cases:
            with self.subTest(code=code), Session(reply).patch():
                with self.assertRaises(PoeRequestError) as caught:
                    self.service(raise_provider_errors=True).call_llm("hỏi")
                self.assertEqual(caught.exception.code, code)
        with patch.object(openrouter_chat.time, "sleep"), Session(
            refused(502), Reply(events=[said("được")])
        ).patch():
            self.assertEqual(self.service().call_llm("hỏi"), "được")


class AdminPageTest(KeyCase):
    fixtures = ["language_small"]

    @classmethod
    def setUpTestData(cls):
        cls.boss = make_profile("key_boss").user
        cls.boss.is_staff = cls.boss.is_superuser = True
        cls.boss.save()
        cls.staff = make_profile("key_staff").user
        cls.staff.is_staff = True
        cls.staff.save()
        cls.staff.user_permissions.set(
            Permission.objects.filter(content_type__model="aikey")
        )

    def setUp(self):
        super().setUp()
        self.client.force_login(self.boss)
        self.list = reverse("admin:judge_aikey_changelist")
        self.new = reverse("admin:judge_aikey_add")
        check = patch.object(keys, "check", return_value=("ok", "Khóa dùng được."))
        self.check = check.start()
        self.addCleanup(check.stop)

    def form(self, **values):
        return {
            "name": "Khóa chính",
            "provider": "openrouter",
            "for_quiz": "on",
            "for_standardization": "on",
            "for_other": "on",
            "order": "1",
            "is_active": "on",
            "new_key": "",
            **values,
        }

    def send(self, url, **values):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(url, self.form(**values), follow=True)

    def test_key_goes_in_and_never_comes_out(self):
        page = self.send(self.new, new_key=f"  {ONE}\n")
        key = AIKey.objects.get()
        self.assertEqual((key.reveal(), key.created_by), (ONE, self.boss))
        edit = reverse("admin:judge_aikey_change", args=[key.pk])
        history = reverse("admin:judge_aikey_history", args=[key.pk])
        for shown in (page, *map(self.client.get, (edit, history, self.list))):
            self.assertEqual(shown.status_code, 200)
            self.assertNotContains(shown, ONE[3:-3])
            self.assertNotContains(shown, key.sealed)
        self.assertContains(self.client.get(edit), "sk-••••••••xyz")
        self.assertNotIn(ONE, str(list(LogEntry.objects.values())))

    def test_invalid_form_does_not_echo_the_key(self):
        page = self.send(self.new, new_key=ONE, name="")
        self.assertFalse(AIKey.objects.exists())
        self.assertNotContains(page, ONE[3:-3])

    def test_edit_keeps_or_replaces_the_key(self):
        key = add(ONE, last_error="billing")
        edit = reverse("admin:judge_aikey_change", args=[key.pk])
        self.send(edit, name="Tên mới")
        key.refresh_from_db()
        self.assertEqual((key.name, key.reveal()), ("Tên mới", ONE))
        self.check.assert_not_called()
        self.send(edit, new_key=TWO)
        key.refresh_from_db()
        self.assertEqual((key.reveal(), key.last_error), (TWO, ""))
        self.check.assert_called_once()

    def test_bad_entries(self):
        add(TWO, name="Cũ")
        for values, words in (
            ({"new_key": ""}, "bắt buộc|required"),
            ({"new_key": "sk-••••••••xyz"}, "Chép lại khóa"),
            ({"new_key": TWO}, "đã có với tên “Cũ”"),
            ({"new_key": "sk-ant-" + "a" * 30}, "Đây là khóa của Anthropic"),
            (
                {"new_key": "sk-ant-" + "a" * 30, "provider": "anthropic"},
                "chỉ dùng được cho Chuẩn hóa",
            ),
        ):
            with self.subTest(values=list(values)):
                page = self.send(self.new, **values)
                self.assertRegex(page.content.decode(), words)
        self.assertEqual(AIKey.objects.count(), 1)

    def test_refused_key_is_saved_with_a_warning(self):
        self.check.return_value = ("credentials", "Nhà cung cấp từ chối khóa này.")
        # Here the commit comes after the response, too late to be on the page.
        with patch.object(AIKeyAdmin, "message_user") as say:
            self.send(self.new, new_key=ONE)
        self.assertIn("từ chối khóa này", str(say.call_args_list))
        self.assertEqual(AIKey.objects.get().last_error, "credentials")

    def test_only_superusers(self):
        key = add(ONE)
        self.client.force_login(self.staff)
        edit = reverse("admin:judge_aikey_change", args=[key.pk])
        for url in (self.list, self.new, edit):
            self.assertEqual(self.client.get(url).status_code, 403)

    @override_settings(QUIZ_AI_ENABLED=None)
    def test_page_says_what_each_task_runs_on(self):
        self.assertContains(self.client.get(self.list), "chưa có khóa", count=3)
        with override_settings(QUIZ_AI_ENABLED=False):
            key = add(TWO)
            self.assertContains(self.client.get(self.list), "đang tắt trong cấu hình")
            key.delete()
        add(ONE, for_other=False)
        page = self.client.get(self.list)
        self.assertContains(page, "1 khóa OpenRouter", count=2)
        self.assertContains(page, "cần khóa OpenRouter hoặc Poe")
        AIKey.objects.update(last_error="billing")
        page = self.client.get(self.list)
        self.assertContains(page, "1 khóa OpenRouter, đang lỗi", count=2)

    def test_check_from_the_list(self):
        key = add(ONE, last_error="quota")
        self.client.post(
            self.list, {"action": "test_keys", "_selected_action": [key.pk]}
        )
        key.refresh_from_db()
        self.assertEqual(key.last_error, "")

    def test_check_stops_in_time_and_names_the_rest(self):
        chosen = [add(ONE, name="Một").pk, add(TWO, name="Hai").pk]
        now = [0.0]

        def slow(*_):
            now[0] += 29
            return "billing", "Khóa đã hết hạn mức chi tiêu."

        self.check.side_effect = slow
        clock = SimpleNamespace(monotonic=lambda: now[0])
        with patch("judge.admin.ai_key.time", clock):
            page = self.client.post(
                self.list,
                {"action": "test_keys", "_selected_action": chosen},
                follow=True,
            )
        self.check.assert_called_once()
        self.assertContains(page, "chưa kiểm tra: Hai.")
        self.assertEqual(AIKey.objects.get(name="Một").last_error, "billing")

    def test_solution_codes_offer_the_model_in_use(self):
        add(ONE)
        Problem.objects.create(
            code="aikeycodes",
            name="Codes",
            description="x",
            group=ProblemGroup.objects.create(name="aikey", full_name="aikey"),
            points=1,
            time_limit=1,
            memory_limit=65536,
        )
        page = self.client.get(reverse("problem_solution_codes", args=["aikeycodes"]))
        self.assertContains(page, f'<option value="{openrouter_chat.model_name()}"')
        self.assertNotContains(page, '<option value="Gemini-3-Flash"')


class CheckTest(KeyCase):
    def test_answers(self):
        left = {"data": {"limit_remaining": 2.798}}
        for status, body, state, words in (
            (200, left, "ok", "còn 2,80 USD"),
            (200, {"data": {"limit_remaining": None}}, "ok", "Khóa dùng được."),
            (200, {"data": {"limit_remaining": 0}}, "billing", "hết hạn mức"),
            (401, {}, "credentials", "từ chối"),
            (500, {}, "unknown", "500"),
        ):
            with self.subTest(status=status), patch(
                "requests.get", return_value=Reply(status, body)
            ):
                found, message = keys.check("openrouter", ONE)
                self.assertEqual(found, state)
                self.assertIn(words, message)

    @override_settings(STANDARDIZATION_OPENROUTER_BASE_URL="https://proxy/v1/")
    def test_asks_the_address_in_use(self):
        with patch("requests.get", return_value=Reply(200, {})) as get:
            keys.check("openrouter", ONE)
        self.assertEqual(get.call_args.args, ("https://proxy/v1/key",))
