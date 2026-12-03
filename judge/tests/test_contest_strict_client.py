"""Static checks on the proctoring scripts for false violations.

The browser behaviour itself is checked by hand (see the PR); these keep the
known causes from coming back: under strict proctoring any native dialog takes
focus from the page, and the blur handler counts that as leaving the exam.
"""

import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


def read(name):
    return (Path(settings.BASE_DIR) / "resources" / name).read_text(encoding="utf-8")


class StrictFalseViolationTest(SimpleTestCase):
    def test_the_ide_uses_no_native_dialog(self):
        # Reset to template used window.confirm(): one counted violation per
        # press for a contestant in a strict contest.
        code = read("ide.js")
        self.assertIsNone(
            re.search(r"(?<![\w.])(window\.)?(confirm|alert|prompt)\(", code)
        )
        self.assertIn("confirmInPage(", code)

    def test_alerts_become_an_in_page_message_in_a_session(self):
        # Clarifications and form errors call alert() on contest pages.
        code = read("contest-strict.js")
        self.assertIn("window.alert = function", code)
        self.assertIn('id="strict-message"', code)

    def test_focus_inside_an_embedded_pdf_is_not_leaving(self):
        code = read("contest-strict.js")
        self.assertIn("/^(IFRAME|EMBED|OBJECT)$/.test(active.tagName)", code)

    def test_foreign_drops_are_blocked(self):
        # Dropping text pastes; dropping a file loads code from it.
        code = read("contest-strict.js")
        self.assertIn("document.addEventListener('drop'", code)
        self.assertIn("'Files'", code)
