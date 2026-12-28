"""The Violations tab, its unban button, and the locked IDE page."""

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from judge.models import ContestViolationLog, Profile
from judge.tests.strict_helpers import StrictContestMixin
from judge.utils.contest_strict import record_violation


@override_settings(LANGUAGE_CODE="en")
class ViolationTabTest(StrictContestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("contest_strict_violations", args=(self.contest.key,))
        self.unban_url = reverse("contest_strict_unban", args=(self.contest.key,))

    def test_a_contestant_cannot_read_the_log(self):
        self.join()
        self.login()
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_the_author_can_read_the_log(self):
        participation = self.join()
        record_violation(participation, ContestViolationLog.PASTE)
        self.login(self.author)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Paste blocked")
        self.assertContains(response, self.participant.username)

    def test_a_superuser_can_read_the_log(self):
        admin = User.objects.create_superuser("strictadmin", "sa@x.invalid", "pw")
        Profile.objects.get_or_create(user=admin, defaults={"language": self.language})
        self.client.force_login(admin)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_the_tab_only_appears_for_strict_contests(self):
        self.login(self.author)
        detail = reverse("contest_view", args=(self.contest.key,))

        self.assertContains(self.client.get(detail), self.url)

        self.contest.is_strict = False
        self.contest.save()
        self.assertNotContains(self.client.get(detail), self.url)

    def test_filtering_by_user(self):
        other = self.make_profile("strictother")
        record_violation(self.join(), ContestViolationLog.PASTE)
        record_violation(self.join(profile=other), ContestViolationLog.CUT)
        self.login(self.author)

        response = self.client.get(self.url, {"user": other.username})

        self.assertEqual(len(response.context["object_list"]), 1)

    def test_unban_clears_the_ban_and_the_counter(self):
        # Disqualification is manual since A18 (the rankings-page button).
        participation = self.join()
        for _ in range(2):
            record_violation(participation, ContestViolationLog.FOCUS_LOST)
        participation.set_disqualified(True)
        participation.refresh_from_db()
        self.assertTrue(participation.is_disqualified)
        self.login(self.author)

        response = self.client.post(self.unban_url, {"participation": participation.id})

        self.assertEqual(response.status_code, 302)
        participation.refresh_from_db()
        self.assertFalse(participation.is_disqualified)
        self.assertEqual(participation.strict_violations, 0)
        self.assertFalse(
            self.contest.banned_users.filter(id=self.participant.id).exists()
        )
        self.assertTrue(
            participation.violations.filter(
                action=ContestViolationLog.ADMIN_UNBAN, is_automated=False
            ).exists()
        )

    def test_a_contestant_cannot_unlock_themselves(self):
        participation = self.join()
        for _ in range(3):
            record_violation(participation, ContestViolationLog.FOCUS_LOST)
        self.client.force_login(self.participant.user)

        response = self.client.post(self.unban_url, {"participation": participation.id})

        self.assertEqual(response.status_code, 403)
        participation.refresh_from_db()
        self.assertIsNotNone(participation.strict_locked_at)

    def test_unlock_lifts_the_lock_and_logs_who_and_why(self):
        participation = self.join()
        for _ in range(3):
            record_violation(participation, ContestViolationLog.FOCUS_LOST)
        self.login(self.author)

        response = self.client.post(
            self.unban_url, {"participation": participation.id, "reason": "wifi"}
        )

        self.assertEqual(response.status_code, 302)
        participation.refresh_from_db()
        self.assertIsNone(participation.strict_locked_at)
        self.assertEqual(participation.strict_violations, 0)
        self.assertIsNone(participation.strict_armed_at)
        entry = participation.violations.get(action=ContestViolationLog.ADMIN_UNLOCK)
        self.assertEqual(entry.moderator, self.author)
        self.assertEqual(entry.detail, "wifi")
        self.assertFalse(entry.is_automated)

    def test_resetting_the_counter_does_not_interrupt_an_active_session(self):
        participation = self.join()
        record_violation(participation, ContestViolationLog.FOCUS_LOST)
        armed_at = participation.strict_armed_at
        last_seen = participation.strict_last_seen
        self.login(self.author)

        response = self.client.post(
            self.unban_url,
            {"participation": participation.id, "operation": "reset_counter"},
        )

        self.assertEqual(response.status_code, 302)
        participation.refresh_from_db()
        self.assertEqual(participation.strict_violations, 0)
        self.assertEqual(participation.strict_armed_at, armed_at)
        self.assertEqual(participation.strict_last_seen, last_seen)
        entry = participation.violations.get(
            action=ContestViolationLog.ADMIN_RESET_COUNTER
        )
        self.assertEqual(entry.moderator, self.author)

    def test_a_stale_reset_counter_button_does_not_unlock_a_participant(self):
        participation = self.join()
        for _ in range(3):
            record_violation(participation, ContestViolationLog.FOCUS_LOST)
        self.login(self.author)

        response = self.client.post(
            self.unban_url,
            {"participation": participation.id, "operation": "reset_counter"},
        )

        self.assertEqual(response.status_code, 302)
        participation.refresh_from_db()
        self.assertIsNotNone(participation.strict_locked_at)
        self.assertEqual(participation.strict_violations, 3)

    def test_a_stale_unlock_button_does_not_lift_a_disqualification(self):
        participation = self.join()
        for _ in range(3):
            record_violation(participation, ContestViolationLog.FOCUS_LOST)
        self.login(self.author)
        page = self.client.get(self.url)
        self.assertContains(page, 'name="operation" value="unlock"')
        participation.refresh_from_db()
        participation.set_disqualified(True)

        response = self.client.post(
            self.unban_url,
            {"participation": participation.id, "operation": "unlock"},
            follow=True,
        )

        self.assertContains(response, "Nothing was changed")
        self.assertContains(response, 'name="operation" value="unban"')
        participation.refresh_from_db()
        self.assertTrue(participation.is_disqualified)

        self.client.post(
            self.unban_url, {"participation": participation.id, "operation": "unban"}
        )
        participation.refresh_from_db()
        self.assertFalse(participation.is_disqualified)

    def test_a_second_click_on_unlock_changes_nothing(self):
        participation = self.join()
        for _ in range(3):
            record_violation(participation, ContestViolationLog.FOCUS_LOST)
        self.login(self.author)

        for _ in range(2):
            self.client.post(
                self.unban_url,
                {"participation": participation.id, "operation": "unlock"},
            )

        self.assertEqual(participation.violations.filter(is_automated=False).count(), 1)

    def test_the_admin_session_reset_is_not_logged_as_an_unban(self):
        participation = self.join()
        self.author.user.is_staff = self.author.user.is_superuser = True
        self.author.user.save()
        self.login(self.author)

        self.client.post(
            reverse("admin:judge_contestparticipation_changelist"),
            {
                "action": "reset_strict_session",
                "_selected_action": [participation.pk],
            },
        )

        participation.refresh_from_db()
        self.assertIsNone(participation.strict_armed_at)
        entry = participation.violations.get(is_automated=False)
        self.assertEqual(entry.action, ContestViolationLog.ADMIN_RESET_SESSION)
        self.assertEqual(entry.moderator, self.author)


@override_settings(LANGUAGE_CODE="en")
class ContestIDETest(StrictContestMixin, TestCase):
    def ide_url(self, problem=None):
        return reverse(
            "contest_ide", args=(self.contest.key, (problem or self.problem).code)
        )

    def test_the_ide_renders_statement_editor_and_sidebar(self):
        self.contest.strict_allow_copy = False
        self.contest.strict_allow_paste = True
        self.contest.save()
        self.join()
        self.login()

        response = self.client.get(self.ide_url())
        body = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertIn('id="problem_submit"', body)
        self.assertIn("ace_source", body)
        self.assertIn("Strict Problem", body)
        self.assertIn("hn-ide is-contest", body)
        self.assertContains(response, 'data-strict-ide="true" data-config=')
        self.assertContains(response, '<body class="strict-contest-session">')
        self.assertContains(response, 'id="ide-submission-details"')
        self.assertContains(response, '"allowCopy": false')
        self.assertContains(response, '"allowPaste": true')

    def test_the_problem_page_redirects_into_the_ide(self):
        self.join()
        self.login()

        response = self.client.get(
            reverse(
                "contest_problem_detail", args=(self.contest.key, self.problem.code)
            )
        )

        self.assertRedirects(response, self.ide_url(), fetch_redirect_response=False)

    def test_the_standalone_submit_page_redirects_into_the_ide(self):
        self.join()
        self.login()

        response = self.client.get(reverse("problem_submit", args=(self.problem.code,)))

        self.assertRedirects(response, self.ide_url(), fetch_redirect_response=False)

    def test_the_ide_does_not_redirect_to_itself(self):
        self.join()
        self.login()
        self.assertEqual(self.client.get(self.ide_url()).status_code, 200)

    def test_anonymous_gets_the_statement_without_the_editor(self):
        # The submit context only exists for an authenticated user, so an
        # unguarded submit pane made this page a 500 for logged-out visitors.
        response = self.client.get(self.ide_url())

        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Strict Problem", body)
        self.assertNotIn('id="problem_submit"', body)

    def test_a_problem_outside_the_contest_is_not_redirected(self):
        self.join()
        self.login()

        response = self.client.get(
            reverse("problem_detail", args=(self.outside_problem.code,))
        )

        self.assertEqual(response.status_code, 200)

    def test_no_redirect_when_the_contest_is_not_strict(self):
        self.contest.is_strict = False
        self.contest.save()
        self.join()
        self.login()

        response = self.client.get(
            reverse(
                "contest_problem_detail", args=(self.contest.key, self.problem.code)
            )
        )

        self.assertEqual(response.status_code, 200)

    def test_a_non_strict_contest_also_has_the_ide(self):
        self.contest.is_strict = False
        self.contest.save()
        self.join()
        self.login()
        response = self.client.get(self.ide_url())
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="ide-submission-details"')

    def test_another_users_submission_is_not_shown(self):
        from judge.models import Submission

        other = self.make_profile("strictsomeoneelse")
        submission = Submission.objects.create(
            user=other, problem=self.problem, language=self.language
        )
        self.join()
        self.login()

        response = self.client.get(self.ide_url(), {"submission": submission.id})

        self.assertEqual(response.status_code, 404)


@override_settings(LANGUAGE_CODE="en")
class StrictBackToProblemTest(StrictContestMixin, TestCase):
    """The contest screens offer a way back to the IDE in a proctored session."""

    def ranking(self):
        return self.client.get(reverse("contest_ranking", args=(self.contest.key,)))

    def test_the_rankings_offer_a_way_back_in_a_strict_session(self):
        self.join()
        self.login()

        self.assertContains(self.ranking(), 'id="strict-back-ide"')

    def test_not_outside_strict_mode(self):
        self.contest.is_strict = False
        self.contest.save()
        self.join()
        self.login()

        self.assertNotContains(self.ranking(), 'id="strict-back-ide"')
