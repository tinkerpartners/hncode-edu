"""Ask both Quiz AI models one short question from this server."""

import io
import time

from django.core.management.base import BaseCommand, CommandError
from PIL import Image, ImageDraw

from judge.utils import quiz_ai
from judge.utils.quiz_paper import PaperError


def _bars():
    """Three bars, the second one highest: readable without any font."""
    picture = Image.new("RGB", (240, 160), "white")
    draw = ImageDraw.Draw(picture)
    for left, top in ((20, 90), (90, 20), (160, 60)):
        draw.rectangle([left, top, left + 45, 150], fill="black")
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


class Command(BaseCommand):
    help = "Kiểm tra key và hai mô hình AI của Quiz từ chính máy chủ này."

    def handle(self, *args, **options):
        if not quiz_ai.enabled():
            raise CommandError(
                "AI của Quiz đang tắt. Đặt QUIZ_AI_ENABLED = True, rồi thêm khóa cho "
                "Quiz ở mục Khóa AI trong admin hoặc đặt OPENROUTER_API_KEY."
            )
        token = "00000000-0000-0000-0000-000000000000"
        question, _ = quiz_ai._draft_question(
            {
                "id": "1",
                "kind": "NU",
                "points": "1",
                "body": "Cột thứ mấy từ trái sang là cột cao nhất?\n\n"
                f"![hình](asset:{token})",
                "options": [],
                "key": "2",
            }
        )
        content = quiz_ai.Content(lambda _: _bars())
        text = content.text(question["body"])
        failed = False
        for role, model in zip(("Giải bài", "Đối chiếu"), quiz_ai._models()):
            start = time.monotonic()
            try:
                data, cost = quiz_ai.ask(
                    "quiz_check",
                    quiz_ai.SOLVE,
                    content.message(
                        f"<de>\n{text}\n</de>\nanswers: một số, chỉ ghi số."
                    ),
                    quiz_ai.SOLVE_SCHEMA,
                    model=model,
                )
                good = quiz_ai._agrees(question, data["answers"])
                note = "dùng được" if good else "gọi được nhưng đọc hình sai"
            except PaperError as error:
                good, cost, note = False, 0, str(error)
            failed |= not good
            self.stdout.write(
                f"{role}: {model} · {note} · {time.monotonic() - start:.1f} giây"
                f" · {cost} USD"
            )
        if failed:
            raise CommandError("Có mô hình chưa dùng được. Chọn mô hình khác.")
