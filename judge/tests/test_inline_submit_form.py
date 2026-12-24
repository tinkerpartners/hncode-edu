import re
from unittest import mock

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from judge.models import Language, Problem, ProblemGroup, Profile, Submission
from judge.tests.strict_helpers import make_online_judge


class SubmitFormFixture(TestCase):
    fixtures = ["language_small"]

    @classmethod
    def setUpTestData(cls):
        cls.language = Language.objects.first()
        cls.user = User.objects.create_user("solver", "s@example.com", "password")
        cls.profile, _ = Profile.objects.get_or_create(
            user=cls.user, defaults={"language": cls.language}
        )
        cls.group, _ = ProblemGroup.objects.get_or_create(
            name="g", defaults={"full_name": "General"}
        )
        cls.problem = Problem.objects.create(
            code="inlinesubmit",
            name="Inline Submit",
            description="Add two numbers.",
            time_limit=1,
            memory_limit=65536,
            points=100,
            partial=False,
            group=cls.group,
            is_public=True,
            date="2020-01-01T00:00:00Z",
        )
        cls.problem.allowed_languages.set(Language.objects.all())


class InlineSubmitFormTests(SubmitFormFixture):
    """The problem detail page carries the submit form inline, so a solution can
    be submitted without navigating to /problem/<code>/submit."""

    def setUp(self):
        self.client = Client()

    def test_problem_page_renders_submit_form_for_authenticated_user(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("problem_detail", args=[self.problem.code]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertIn('id="submit-form"', html)
        self.assertIn('id="problem_submit"', html)

    def test_inline_form_posts_to_the_submit_view(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("problem_detail", args=[self.problem.code]))
        submit_url = reverse("problem_submit", args=[self.problem.code])
        self.assertIn('action="%s"' % submit_url, response.content.decode())

    def test_inline_action_keeps_the_dedicated_submit_page_available(self):
        """The primary action stays on the problem; the full submit page remains linked."""
        self.client.force_login(self.user)
        response = self.client.get(reverse("problem_detail", args=[self.problem.code]))
        html = response.content.decode()
        self.assertIn(
            'href="%s"' % reverse("problem_submit", args=[self.problem.code]), html
        )
        self.assertIn('href="#submit-form"', html)

    def test_anonymous_user_gets_no_inline_form(self):
        response = self.client.get(reverse("problem_detail", args=[self.problem.code]))
        self.assertEqual(response.status_code, 200)
        html = response.content.decode()
        self.assertNotIn('id="submit-form"', html)
        # ... and the sidebar still links out to the login-gated submit page.
        self.assertIn(
            'href="%s"' % reverse("problem_submit", args=[self.problem.code]), html
        )

    def test_dedicated_submit_page_still_renders(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("problem_submit", args=[self.problem.code]))
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="problem_submit"', response.content.decode())


class SubmitFormAccountTests(SubmitFormFixture):
    """A page left open while another account signs in in the same browser."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        make_online_judge(cls.language).problems.add(cls.problem)
        cls.other = User.objects.create_user("other", "o@example.com", "password")
        Profile.objects.get_or_create(
            user=cls.other, defaults={"language": cls.language}
        )

    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)
        self.submit_url = reverse("problem_submit", args=[self.problem.code])

    def rendered_form(self, url):
        html = self.client.get(url).content.decode()
        form = html[html.index('id="problem_submit"') :]
        fields = {}
        for name in ("csrfmiddlewaretoken", "ide_profile"):
            pattern = rf"""name=["']{name}["'] value=["']([^"']*)"""
            fields[name] = re.search(pattern, form).group(1)
        return fields

    def sign_in(self, username):
        """Through the real page, which gives the browser a new CSRF cookie."""
        self.client.logout()
        self.client.cookies["django_language"] = "en"
        self.client.get(reverse("auth_login"))
        response = self.client.post(
            reverse("auth_login"),
            {
                "username": username,
                "password": "password",
                "csrfmiddlewaretoken": self.client.cookies["csrftoken"].value,
            },
        )
        self.assertEqual(response.status_code, 302)

    def post(self, fields, **extra):
        data = {"source": "print(3)", "language": self.language.id, "judge": ""}
        with mock.patch("judge.models.Submission.judge", return_value=True):
            return self.client.post(self.submit_url, {**data, **fields}, **extra)

    def test_both_forms_name_the_account_they_were_rendered_for(self):
        self.sign_in("solver")
        for url in (
            reverse("problem_detail", args=[self.problem.code]),
            self.submit_url,
        ):
            with self.subTest(url=url):
                self.assertEqual(
                    self.rendered_form(url)["ide_profile"], str(self.profile.pk)
                )

    def test_same_account_can_submit_with_the_renewed_token(self):
        self.sign_in("solver")
        fields = self.rendered_form(self.submit_url)
        self.sign_in("solver")
        self.assertEqual(self.post(fields).status_code, 403)
        fields["csrfmiddlewaretoken"] = self.client.cookies["csrftoken"].value
        self.assertEqual(self.post(fields).status_code, 302)
        self.assertEqual(Submission.objects.get().user, self.profile)

    def test_other_account_is_refused_even_with_the_renewed_token(self):
        self.sign_in("solver")
        fields = self.rendered_form(self.submit_url)
        self.sign_in("other")
        fields["csrfmiddlewaretoken"] = self.client.cookies["csrftoken"].value
        page = self.post(fields)
        self.assertContains(page, "opened with another account", status_code=409)
        self.assertContains(page, "Not submitted", status_code=409)
        ajax = self.post(fields, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(ajax.status_code, 409)
        self.assertIn("opened with another account", ajax.json()["error"])
        self.assertFalse(Submission.objects.exists())
