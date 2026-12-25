"""Only people an admin has allowed may create groups."""

from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase, override_settings
from django.urls import reverse

from judge.models import Language, Organization, Profile


@override_settings(LANGUAGE_CODE="en")
class OrganizationCreatePermissionTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.language, _ = Language.objects.get_or_create(
            key="PY3",
            defaults={
                "name": "Python 3",
                "short_name": "PY3",
                "common_name": "Python",
                "ace": "python",
                "pygments": "python3",
                "template": "",
            },
        )

    def setUp(self):
        self.user = User.objects.create_user("orgmaker", "o@x.invalid", "pw")
        self.profile, _ = Profile.objects.get_or_create(
            user=self.user, defaults={"language": self.language}
        )
        self.add_url = reverse("organization_add")
        self.list_url = reverse("organization_list")

    def post_group(self, slug="new-group"):
        return self.client.post(
            self.add_url,
            {
                "name": "New Group",
                "slug": slug,
                "short_name": "NG",
                "about": "About",
                "visibility_mode": "public",
                "participation_mode": "direct",
            },
        )

    def allow(self, user=None):
        (user or self.user).user_permissions.add(
            Permission.objects.get(codename="add_organization")
        )

    def test_anonymous_visitors_are_sent_to_login(self):
        response = self.client.get(self.add_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("auth_login"), response["Location"])

    def test_ordinary_users_cannot_create_groups(self):
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get(self.list_url), self.add_url)
        response = self.client.get(self.add_url)
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "not allowed to create groups", status_code=403)
        self.assertEqual(self.post_group().status_code, 403)
        self.assertFalse(Organization.objects.filter(slug="new-group").exists())

    def test_users_with_the_permission_create_groups(self):
        self.allow()
        self.client.force_login(self.user)
        self.assertContains(self.client.get(self.list_url), self.add_url)
        self.assertEqual(self.client.get(self.add_url).status_code, 200)
        self.assertEqual(self.post_group().status_code, 302)
        group = Organization.objects.get(slug="new-group")
        self.assertEqual(group.registrant, self.profile)
        self.assertTrue(group.admins.filter(pk=self.profile.pk).exists())

    def test_the_permission_can_come_from_an_auth_group(self):
        teachers = Group.objects.create(name="Teachers")
        teachers.permissions.add(Permission.objects.get(codename="add_organization"))
        self.user.groups.add(teachers)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.add_url).status_code, 200)

    def test_superusers_always_can(self):
        admin = User.objects.create_superuser("orgadmin", "a@x.invalid", "pw")
        Profile.objects.get_or_create(user=admin, defaults={"language": self.language})
        self.client.force_login(admin)
        self.assertContains(self.client.get(self.list_url), self.add_url)
        self.assertEqual(self.client.get(self.add_url).status_code, 200)
