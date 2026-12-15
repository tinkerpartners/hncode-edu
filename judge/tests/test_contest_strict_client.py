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
            "$(document).trigger('hn:set-end', [data.end_time, state.shownEnd])",
            read("contest-strict.js"),
        )

    def test_a_countdown_follows_every_later_move(self):
        # Matching only the rendered end broke the second extension for the
        # header (and the first for screens opened after one).
        self.assertIn("state.shownEnd = data.end_time;", read("contest-strict.js"))
        self.assertIn("shown !== end_time.getTime()", read("common.js"))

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


def read_template(name):
    return (Path(settings.BASE_DIR) / "templates" / name).read_text(encoding="utf-8")


class StrictDialogTest(SimpleTestCase):
    def test_no_focus_loss_is_exempted_for_native_dialogs(self):
        # Exempting blur while a native confirm() was open let a contestant
        # switch apps for as long as the dialog stayed up (and Chromium drops
        # fullscreen for the dialog anyway).
        code = read("contest-strict.js")
        self.assertNotIn("dialogUntil", code)
        self.assertNotIn("wrapNativeDialog", code)
        self.assertIn("window.hnStrictConfirm = function", code)

    def test_confirms_a_contestant_reaches_ask_in_page(self):
        common = read("common.js")
        self.assertIn("window.hnConfirm = function", common)
        self.assertIn("function hn_confirm_submit(e, message)", common)
        media = read_template("contest/media-js.html")
        self.assertEqual(media.count("return hn_confirm_submit(e, "), 2)
        self.assertNotIn("return confirm(", media)
        self.assertIn(
            "return hn_confirm_submit(event, ",
            read_template("exam_library/leave-form.html"),
        )
        take = read_template("quiz/take.html")
        self.assertIn("window.hnConfirm(deleteConfirmText).then(", take)
        self.assertNotIn("confirm(deleteConfirmText)) return", take)

    def test_the_quiz_waits_for_its_time_up_message(self):
        self.assertIn("window.hnStrictAlert(expired).then(leave);", read("quiz.js"))
        self.assertIn("window.hnStrictAlert = function", read("contest-strict.js"))

    def test_every_quiz_page_loads_the_same_quiz_js(self):
        import re

        versions = set()
        for path in (Path(settings.BASE_DIR) / "templates").rglob("*.html"):
            versions.update(
                re.findall(r"static\('quiz\.js'\) }}\?v=(\w+)", path.read_text(encoding="utf-8"))
            )
        self.assertEqual(len(versions), 1, versions)


class StrictBackLinkScriptTest(SimpleTestCase):
    def test_the_ide_is_remembered_and_the_link_pointed_at_it(self):
        code = read("contest-strict.js")
        self.assertIn("'hn-strict:last-ide:' + config.key", code)
        self.assertIn("document.getElementById('strict-back-ide')", code)
        # Refreshed after every in-page screen change, not only on load.
        self.assertGreaterEqual(code.count("refreshBackLink();"), 2)
