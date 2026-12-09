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


class StrictClockTest(SimpleTestCase):
    def test_every_countdown_with_the_same_end_takes_a_new_end(self):
        # The contest info and problems pages count down to the same end as
        # the header clock; all of them follow an extension.
        self.assertIn("$(document).on('hn:set-end'", read("common.js"))
        self.assertIn(
            "$(document).trigger('hn:set-end', [data.end_time, given.replace(' ', 'T')])",
            read("contest-strict.js"),
        )

    def test_only_a_running_armed_session_holds_the_clock(self):
        # Holding at zero used to follow the body class, which locked, banned
        # and unsupported screens also carry: they froze at 00:00:00 for good.
        common = read("common.js")
        self.assertIn("window.hnStrictHoldsClock()", common)
        self.assertNotIn("classList.contains('strict-contest-session')", common)
        strict = read("contest-strict.js")
        self.assertIn(
            "return state.armed && !state.teardown && !state.banned;", strict
        )
        self.assertIn("$(document).on('hn:countdown-ended'", strict)

    def test_an_unarmed_page_keeps_the_delayed_reload(self):
        # Reloading at once loops every second when the client clock is fast.
        # The strict handler never reloads; the countdown does, after 2 s.
        self.assertNotIn("location.reload", read("contest-strict.js").split("hn:countdown-ended")[1][:600])
        self.assertRegex(
            read("common.js"),
            r"setTimeout\(function\(\) \{\s*window\.location\.reload\(\);\s*\}, 2000\)",
        )

    def test_the_locked_screen_reloads_when_the_contest_is_over(self):
        self.assertIn("data.ok === false && data.state === 'inactive'", read("contest-strict.js"))


class StrictDialogTest(SimpleTestCase):
    def test_native_confirm_and_prompt_are_not_counted(self):
        # Dozens of confirm() callers (leaving the contest among them) would
        # each count as leaving the exam.
        code = read("contest-strict.js")
        self.assertIn("wrapNativeDialog('confirm');", code)
        self.assertIn("wrapNativeDialog('prompt');", code)
        self.assertIn("Date.now() < state.dialogUntil", code)

    def test_the_quiz_waits_for_its_time_up_message(self):
        self.assertIn("window.hnStrictAlert(expired).then(leave);", read("quiz.js"))
        self.assertIn("window.hnStrictAlert = function", read("contest-strict.js"))


class StrictBackLinkScriptTest(SimpleTestCase):
    def test_the_ide_is_remembered_and_the_link_pointed_at_it(self):
        code = read("contest-strict.js")
        self.assertIn("'hn-strict:last-ide:' + config.key", code)
        self.assertIn("document.getElementById('strict-back-ide')", code)
        # Refreshed after every in-page screen change, not only on load.
        self.assertGreaterEqual(code.count("refreshBackLink();"), 2)
