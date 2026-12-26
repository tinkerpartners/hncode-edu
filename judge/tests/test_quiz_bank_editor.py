"""Writing and editing one question of the bank in the editor of papers."""

import io
import re
from copy import deepcopy

from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image

from judge.models import QuizPaperAsset, QuizPaperBankItem
from judge.tests.test_quiz_after_assign import AfterAssignCase

QUESTION = {
    "id": "1",
    "kind": "MC",
    "points": "1",
    "body": "2 + 2 bằng mấy?",
    "options": [{"id": "a", "text": "3"}, {"id": "b", "text": "4"}],
    "key": ["b"],
}


def paper(*questions, **group):
    return {
        "sections": [
            {
                "id": "bank",
                "title": "Ngân hàng",
                "groups": [
                    {
                        "id": "g1",
                        "title": "",
                        "prompt": "",
                        "questions": deepcopy(list(questions)),
                        **group,
                    }
                ],
            }
        ]
    }


def picture():
    raw = io.BytesIO()
    Image.new("RGB", (8, 8), "navy").save(raw, "PNG")
    return SimpleUploadedFile("a.png", raw.getvalue(), "image/png")


class BankEditorTest(AfterAssignCase):
    def desk(self, action, pk=0, **body):
        return self.client.post(
            reverse("paper_bank_save", args=[pk]),
            {"action": action, **body},
            content_type="application/json",
        )

    def store(self, content, pk=0, title="Câu mẫu", **body):
        return self.desk("store", pk, title=title, paper=content, **body)

    def upload(self, pk=0):
        response = self.client.post(
            reverse("paper_bank_upload", args=[pk]), {"image": picture()}
        )
        self.assertEqual(response.status_code, 200, response.content[:300])
        link = response.json()["image"]
        return link, re.search(r"asset:([a-f0-9-]{36})", link)[1]

    def item(self):
        return QuizPaperBankItem.objects.get()

    def test_bank_has_two_different_roads(self):
        page = self.client.get(reverse("question_bank_list"))
        self.assertContains(page, reverse("paper_bank_new"))
        self.assertContains(page, f'"{reverse("paper_bank_import")}"')
        self.assertNotContains(page, "paste=1")
        editor = self.client.get(reverse("paper_bank_new"))
        self.assertContains(editor, 'data-desk="0"')
        self.assertContains(editor, "Lưu và viết câu tiếp")
        self.assertNotContains(editor, 'pe-panel-assignments" data-paper-panel')

    def test_a_question_is_written_opened_and_edited(self):
        saved = self.store(
            paper(QUESTION), labels={"subject": "Toán", "topic": "Cộng", "tags": "dễ"}
        ).json()
        item = self.item()
        self.assertEqual((item.pk, item.kind), (saved["id"], "MC"))
        self.assertEqual((item.subject, item.topic, item.tags), ("Toán", "Cộng", "dễ"))
        self.assertEqual(item.owner, self.author.profile)
        page = self.client.get(reverse("paper_saved_group", args=[item.pk]))
        self.assertContains(page, f'data-desk="{item.pk}"')
        self.assertEqual(page.context_data["draft"]["data"], item.data)
        self.assertContains(page, "Xóa khỏi ngân hàng")
        changed = {**QUESTION, "body": "2 + 3 bằng mấy?"}
        again = self.store(paper(changed), item.pk, revision=saved["revision"])
        self.assertEqual(again.status_code, 200, again.content[:300])
        self.assertNotEqual(again.json()["revision"], saved["revision"])
        stale = self.store(paper(QUESTION), item.pk, revision=saved["revision"])
        self.assertEqual(stale.status_code, 409)
        body = self.item().data["sections"][0]["groups"][0]["questions"][0]["body"]
        self.assertEqual(body, "2 + 3 bằng mấy?")

    def test_a_cluster_is_one_item(self):
        second = {**QUESTION, "id": "2", "body": "Câu hai?"}
        self.assertEqual(
            self.store(paper(QUESTION, second, prompt="Đoạn đọc")).status_code, 200
        )
        self.assertEqual(self.item().kind, "")
        two = paper(QUESTION)
        two["sections"][0]["groups"].append(
            {"id": "g2", "title": "", "prompt": "", "questions": [second]}
        )
        for wrong in (two, {"sections": []}, {}, None, paper(), {"sections": [1]}):
            self.assertEqual(self.store(wrong).status_code, 400, wrong)
        unfinished = {k: v for k, v in QUESTION.items() if k != "key"}
        self.assertEqual(self.store(paper(unfinished)).status_code, 400)
        self.assertEqual(QuizPaperBankItem.objects.count(), 1)

    def test_pictures_belong_to_the_writer_then_to_the_item(self):
        link, token = self.upload()
        draft = reverse("paper_bank_asset", args=[0, token])
        shown = self.desk("render", texts=[link]).json()["html"][0]
        self.assertIn(draft, shown)
        self.assertEqual(self.client.get(draft)["Content-Type"], "image/png")
        content = paper({**QUESTION, "body": "Xem hình\n\n" + link})
        # Somebody else can neither see the picture nor use it in an item.
        self.outside.user_permissions.add(Permission.objects.get(codename="add_quiz"))
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(draft).status_code, 404)
        self.assertEqual(self.store(content).status_code, 400)
        self.client.force_login(self.author)
        self.assertEqual(self.store(content).status_code, 400)
        link, token = self.upload()
        content = paper({**QUESTION, "body": "Xem hình\n\n" + link})
        saved = self.store(content).json()
        kept = reverse("paper_bank_asset", args=[saved["id"], token])
        # The item still shows it in a later session, and can be saved again.
        self.client.force_login(self.author)
        self.client.session.flush()
        self.client.force_login(self.author)
        self.assertEqual(self.client.get(kept).status_code, 200)
        self.assertEqual(
            self.store(content, saved["id"], revision=saved["revision"]).status_code,
            200,
        )
        # A paper takes its own copy, so removing the item leaves the paper whole.
        taken = self.post_json(
            "bank", {"action": "load", "source": "paper", "id": saved["id"]}
        ).json()["group"]
        copied = re.search(r"asset:([a-f0-9-]{36})", taken["questions"][0]["body"])[1]
        self.assertNotEqual(copied, token)
        self.client.post(
            reverse("paper_saved_group", args=[saved["id"]]),
            {"action": "delete", "revision": self.item().updated_at.isoformat()},
        )
        self.assertFalse(QuizPaperBankItem.objects.exists())
        self.assertFalse(QuizPaperAsset.objects.filter(token=token).exists())
        self.assertTrue(QuizPaperAsset.objects.filter(token=copied).exists())

    def test_item_saved_from_a_paper_keeps_the_picture_of_the_paper(self):
        response = self.client.post(self.route("import"), {"image": picture()})
        link = response.json()["image"]
        token = re.search(r"asset:([a-f0-9-]{36})", link)[1]
        group = paper({**QUESTION, "body": link})["sections"][0]["groups"][0]
        pk = self.post_json(
            "bank", {"action": "store", "title": "Từ đề", "group": group}
        ).json()["id"]
        url = reverse("paper_bank_asset", args=[pk, token])
        self.assertEqual(self.client.get(url).status_code, 200)
        item = self.item()
        self.assertEqual(
            self.store(item.data, pk, revision=item.updated_at.isoformat()).status_code,
            200,
        )
        self.client.post(
            reverse("paper_saved_group", args=[pk]),
            {"action": "delete", "revision": self.item().updated_at.isoformat()},
        )
        self.assertTrue(
            QuizPaperAsset.objects.filter(token=token, quiz=self.quiz).exists()
        )

    def test_delete_refuses_an_item_that_changed(self):
        saved = self.store(paper(QUESTION)).json()
        url = reverse("paper_saved_group", args=[saved["id"]])
        self.client.post(url, {"action": "delete", "revision": "cũ"})
        self.assertTrue(QuizPaperBankItem.objects.exists())

    def test_preview_has_no_answer(self):
        explained = {**QUESTION, "explanation": "Vì hai cộng hai"}
        page = self.desk("preview", paper=paper(explained))
        self.assertContains(page, "2 + 2 bằng mấy?")
        self.assertNotContains(page, "Vì hai cộng hai")
        self.assertFalse(QuizPaperBankItem.objects.exists())

    def test_only_the_owner_and_people_who_make_quizzes(self):
        saved = self.store(paper(QUESTION)).json()
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("paper_bank_new")).status_code, 403)
        self.assertEqual(self.store(paper(QUESTION)).status_code, 403)
        self.assertEqual(self.desk("render", texts=["x"]).status_code, 403)
        self.assertNotContains(
            self.client.get(reverse("question_bank_list")), reverse("paper_bank_new")
        )
        self.outside.user_permissions.add(Permission.objects.get(codename="add_quiz"))
        self.client.force_login(self.outside)
        for response in (
            self.client.get(reverse("paper_saved_group", args=[saved["id"]])),
            self.store(paper(QUESTION), saved["id"], revision=saved["revision"]),
            self.client.post(
                reverse("paper_bank_upload", args=[saved["id"]]), {"image": picture()}
            ),
        ):
            self.assertEqual(response.status_code, 404)
