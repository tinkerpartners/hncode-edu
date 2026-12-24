"""The submission liveness gate.

This is the only part of strict mode a hostile client cannot route around: with
no armed, still-beating proctored session there is no submission, whatever the
browser does or does not report.
"""

from datetime import timedelta
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from judge.models import (
    ContestParticipation,
    ContestViolationLog,
    Language,
    ProblemData,
    Submission,
)
from judge.tests.strict_helpers import StrictContestMixin, make_online_judge
from judge.utils.contest_strict import record_violation


@override_settings(LANGUAGE_CODE="en")
class StrictSubmitGateTest(StrictContestMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse("problem_submit", args=(self.problem.code,))

    def submit(self):
        return self.client.post(
            self.url,
            {
                "source": "print(1)",
                "language": self.language.id,
                "judge": "",
            },
        )

    def assert_no_submission(self):
        self.assertFalse(
            Submission.objects.filter(
                user=self.participant, problem=self.problem
            ).exists()
        )

    def test_never_armed_is_refused(self):
        self.join(armed=False)
        self.login()

        response = self.submit()

        self.assertEqual(response.status_code, 403)
        self.assert_no_submission()

    def test_stale_session_is_refused(self):
        participation = self.join()
        ContestParticipation.objects.filter(pk=participation.pk).update(
            strict_last_seen=timezone.now() - timedelta(minutes=5)
        )
        self.login()

        response = self.submit()

        self.assertEqual(response.status_code, 403)
        self.assert_no_submission()

    def test_disqualified_is_refused(self):
        participation = self.join()
        participation.is_disqualified = True
        participation.save(update_fields=["is_disqualified"])
        self.login()

        self.assertEqual(self.submit().status_code, 403)
        self.assert_no_submission()

    def test_a_live_session_may_submit(self):
        self.join()
        self.login()

        response = self.submit()

        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            Submission.objects.filter(
                user=self.participant, problem=self.problem
            ).exists()
        )

    @mock.patch("judge.judgeapi.judge_request")
    def test_teacher_resetting_the_counter_keeps_ide_submission_available(self, judge):
        judge.side_effect = lambda packet, reply=True: {
            "name": "submission-received",
            "submission-id": packet["submission-id"],
        }
        participation = self.join()
        record_violation(participation, ContestViolationLog.FOCUS_LOST)
        self.login(self.author)
        reset = self.client.post(
            reverse("contest_strict_unban", args=(self.contest.key,)),
            {"participation": participation.id, "operation": "reset_counter"},
        )
        self.assertEqual(reset.status_code, 302)

        self.login()
        response = self.client.post(
            "%s?ide=%s" % (self.url, self.contest.key),
            {"source": "print(1)", "language": self.language.id, "judge": ""},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )

        self.assertEqual(response.status_code, 201)
        submission = Submission.objects.get(pk=response.json()["id"])
        self.assertEqual(submission.user, self.participant)
        self.assertEqual(submission.problem, self.problem)
        judge.assert_called_once()

    def test_a_non_strict_contest_is_unaffected(self):
        self.contest.is_strict = False
        self.contest.save()
        self.join(armed=False)
        self.login()

        self.assertEqual(self.submit().status_code, 302)
        self.assertTrue(
            Submission.objects.filter(
                user=self.participant, problem=self.problem
            ).exists()
        )

    def test_submitting_from_the_ide_returns_to_the_ide(self):
        self.join()
        self.login()

        response = self.client.post(
            "%s?ide=%s" % (self.url, self.contest.key),
            {"source": "print(1)", "language": self.language.id, "judge": ""},
        )

        self.assertEqual(response.status_code, 302)
        submission = Submission.objects.get(user=self.participant, problem=self.problem)
        self.assertEqual(
            response["Location"],
            "%s?submission=%d"
            % (
                reverse("contest_ide", args=(self.contest.key, self.problem.code)),
                submission.id,
            ),
        )


@override_settings(LANGUAGE_CODE="en")
class StrictSourceFileTest(StrictContestMixin, TestCase):
    """Loading code from a file is pasting by another name: a proctored session
    refuses it on the server too, not just by hiding the IDE button."""

    def setUp(self):
        super().setUp()
        self.url = reverse("problem_submit", args=(self.problem.code,))

    def submit_with_file(self, **extra):
        upload = SimpleUploadedFile("sol.py", b"print(1)\n", content_type="text/plain")
        return self.client.post(
            self.url,
            {
                "source": "print(1)",
                "language": self.language.id,
                "judge": "",
                "source_file": upload,
            },
            **extra,
        )

    def test_a_code_file_is_refused_in_a_strict_contest(self):
        self.join()
        self.login()

        response = self.submit_with_file()

        self.assertEqual(response.status_code, 403)
        self.assertContains(
            response,
            "Loading code from a file is disabled in this contest.",
            status_code=403,
        )
        self.assertFalse(Submission.objects.filter(user=self.participant).exists())

    def test_the_async_ide_gets_the_reason(self):
        self.join()
        self.login()

        response = self.submit_with_file(HTTP_X_REQUESTED_WITH="XMLHttpRequest")

        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json()["error"],
            "Loading code from a file is disabled in this contest.",
        )
        self.assertFalse(Submission.objects.filter(user=self.participant).exists())

    def test_a_direct_upload_key_is_refused_too(self):
        self.join()
        self.login()

        response = self.client.post(
            self.url,
            {
                "source": "print(1)",
                "language": self.language.id,
                "judge": "",
                "uploaded_file_key": "submissions/abc.py",
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Submission.objects.filter(user=self.participant).exists())

    def test_typed_code_is_still_accepted(self):
        self.join()
        self.login()

        response = self.client.post(
            self.url,
            {"source": "print(1)", "language": self.language.id, "judge": ""},
        )

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Submission.objects.filter(user=self.participant).exists())

    def test_a_non_strict_contest_keeps_file_loading(self):
        self.contest.is_strict = False
        self.contest.save()
        self.join(armed=False)
        self.login()

        self.assertEqual(self.submit_with_file().status_code, 302)
        self.assertTrue(Submission.objects.filter(user=self.participant).exists())

    def test_the_strict_ide_has_no_load_from_file_button(self):
        self.join()
        self.login()

        response = self.client.get(
            reverse("contest_ide", args=(self.contest.key, self.problem.code))
        )

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, 'id="ide-upload"')


@override_settings(LANGUAGE_CODE="en")
class StrictFileLanguageTest(StrictContestMixin, TestCase):
    """Output-only and Scratch submissions *are* files. Production data does not
    set Language.file_only on them, so the strict check must decide by language
    key, the same way ProblemSubmitForm decides whether to accept the file."""

    def setUp(self):
        super().setUp()
        self.url = reverse("problem_submit", args=(self.problem.code,))

    def file_language(self, key):
        language = Language.objects.create(
            key=key,
            name=key,
            short_name=key,
            common_name=key,
            ace="text",
            pygments="text",
            template="",
            file_only=False,
        )
        make_online_judge(language)
        self.problem.allowed_languages.add(language)
        return language

    def submit_file(self, language, name, content=b"x"):
        return self.client.post(
            self.url,
            {
                # The page fills the hidden source field; clean() replaces it
                # with the stored file's URL.
                "source": name,
                "language": language.id,
                "judge": "",
                "source_file": SimpleUploadedFile(name, content),
            },
        )

    def test_a_scratch_project_is_accepted(self):
        language = self.file_language("SCAT")
        self.join()
        self.login()

        response = self.submit_file(language, "game.sb3")

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Submission.objects.filter(user=self.participant).exists())

    def test_an_output_only_archive_is_accepted(self):
        ProblemData.objects.create(problem=self.problem, output_only=True)
        language = self.file_language("OUTPUT")
        self.join()
        self.login()

        response = self.submit_file(language, "out.zip")

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Submission.objects.filter(user=self.participant).exists())

    def test_output_on_a_normal_problem_is_still_refused(self):
        language = self.file_language("OUTPUT")
        self.join()
        self.login()

        response = self.submit_file(language, "out.zip")

        self.assertEqual(response.status_code, 403)
        self.assertFalse(Submission.objects.filter(user=self.participant).exists())
