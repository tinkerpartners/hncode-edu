"""IDE layout controls: two or three columns, a foldable statement with its
own text size, and a way back to the rankings from the contest IDE."""

from unittest.mock import patch

from django.test import TestCase, override_settings
from django.urls import reverse

from judge.models import Contest
from judge.tests.strict_helpers import StrictContestMixin


@override_settings(LANGUAGE_CODE="en")
class IDELayoutTest(StrictContestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.contest.is_strict = False
        self.contest.save()

    def contest_ide(self):
        return self.client.get(
            reverse("contest_ide", args=(self.contest.key, self.problem.code))
        )

    def test_practice_ide_has_the_layout_controls(self):
        self.login()
        html = self.client.get(
            reverse("problem_ide", args=[self.outside_problem.code])
        ).content.decode()
        for control in (
            "ide-layout-toggle",
            "ide-left-toggle",
            "ide-statement-font-inc",
            "ide-statement-font-dec",
        ):
            self.assertIn(f'id="{control}"', html)
        # Outside a contest there are no rankings to go back to.
        self.assertNotIn('id="ide-ranking"', html)

    def test_contest_ide_links_to_the_rankings(self):
        self.join()
        self.login()
        response = self.contest_ide()
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="ide-ranking"')
        self.assertContains(
            response, reverse("contest_ranking", args=(self.contest.key,))
        )

    def test_no_rankings_link_without_scoreboard_access(self):
        self.join()
        self.login()
        with patch.object(Contest, "can_see_own_scoreboard", return_value=False):
            response = self.contest_ide()
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="ide-ranking"')

    def test_three_columns_is_the_default_layout(self):
        self.join()
        self.login()
        html = self.contest_ide().content.decode()
        # Rendered three-column, so there is no two-column flash before ide.js
        # applies a saved choice.
        self.assertRegex(html, r'id="hn-ide" class="hn-ide[^"]* is-three-col"')
        self.assertRegex(html, r'id="ide-layout-toggle" aria-pressed="true"')

    def test_a_saved_two_column_choice_applies_before_first_paint(self):
        # Otherwise two-column users see three columns collapse on every load.
        self.join()
        self.login()
        html = self.contest_ide().content.decode()
        root = html.index('id="hn-ide"')
        script = html.index("localStorage.getItem('hn-ide:layout') === '2'")
        self.assertLess(root, script)
        self.assertLess(script, html.index('class="hn-ide-bar"'))


class IDELayoutScriptTest(TestCase):
    """The layout preference must say both ways, or the default could never be
    left: only a saved two-column choice turns three columns off."""

    def setUp(self):
        from pathlib import Path

        from django.conf import settings

        self.js = (Path(settings.BASE_DIR) / "resources" / "ide.js").read_text(
            encoding="utf-8"
        )

    def test_both_choices_are_saved(self):
        self.assertIn("store('hn-ide:layout', on ? '3' : '2')", self.js)

    def test_only_a_saved_two_column_choice_opts_out(self):
        self.assertIn("setThreeColumns(store('hn-ide:layout') !== '2', false)", self.js)
