"""A proctored page left open while another account signs in in the same browser.

The page still belongs to the account it was rendered for, but its requests now
carry the other account's session. They must not touch that account, and the page
must be able to carry on once its own account is back.
"""

import json
import re
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from judge.models import ContestViolationLog
from judge.tests.strict_helpers import StrictContestMixin
from judge.utils.contest_strict import HEARTBEAT_GRACE, strict_session_ok

OTHER_ACCOUNT = {"ok": False, "state": "other_account"}


@override_settings(LANGUAGE_CODE="en")
class StrictAccountTest(StrictContestMixin, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.other = self.make_profile("strictother")
        self.participation = self.join()

    def post(self, name, **payload):
        return self.client.post(
            reverse(name, args=(self.contest.key,)),
            data=json.dumps(payload),
            content_type="application/json",
        )

    def event(self, **payload):
        return self.post("contest_strict_event", **payload)

    def beat(self, **payload):
        return self.post("contest_strict_heartbeat", fullscreen=True, **payload)

    def silence(self, participation):
        """Let the session go quiet for longer than the submit gate allows."""
        last_seen = timezone.now() - timedelta(seconds=HEARTBEAT_GRACE + 30)
        participation.strict_last_seen = last_seen
        participation.save(update_fields=["strict_last_seen"])
        return last_seen

    def test_another_participant_is_neither_charged_nor_kept_alive(self):
        theirs = self.join(profile=self.other)
        last_seen = self.silence(theirs)
        self.login(self.other)

        for action in (
            ContestViolationLog.FOCUS_LOST,
            ContestViolationLog.PASTE,
            ContestViolationLog.SESSION_START,
            ContestViolationLog.GRACE_EXPIRED,
        ):
            with self.subTest(action=action):
                response = self.event(action=action, profile=self.participant.pk)
                self.assertEqual(response.json(), OTHER_ACCOUNT)
        response = self.beat(profile=self.participant.pk)
        self.assertEqual(response.json(), OTHER_ACCOUNT)

        theirs.refresh_from_db()
        self.assertEqual(theirs.strict_violations, 0)
        self.assertEqual(theirs.strict_last_seen, last_seen)
        self.assertIsNone(theirs.strict_locked_at)
        self.assertFalse(ContestViolationLog.objects.exists())

    def test_an_account_outside_the_contest_does_not_disarm_the_page(self):
        # "inactive" would tear the page down for good.
        self.login(self.other)
        response = self.beat(profile=self.participant.pk)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), OTHER_ACCOUNT)

    def test_the_gate_stays_shut_until_the_own_account_beats_again(self):
        self.silence(self.participation)
        self.login(self.other)
        self.beat(profile=self.participant.pk)
        self.participation.refresh_from_db()
        self.assertFalse(strict_session_ok(self.participation)[0])

        self.login()
        response = self.beat(profile=self.participant.pk)
        self.assertTrue(response.json()["ok"])
        self.participation.refresh_from_db()
        self.assertTrue(strict_session_ok(self.participation)[0])
        # The time away is on record.
        self.assertTrue(
            self.participation.violations.filter(
                action=ContestViolationLog.STRICT_GAP
            ).exists()
        )

    def test_the_own_account_is_counted_as_usual(self):
        self.login()
        data = self.event(
            action=ContestViolationLog.FOCUS_LOST, profile=self.participant.pk
        ).json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["violations"], 1)

    def test_a_page_from_before_the_deploy_works_as_before(self):
        self.login()
        data = self.event(action=ContestViolationLog.FOCUS_LOST).json()
        self.assertEqual(data["violations"], 1)
        self.assertTrue(self.beat().json()["ok"])

        self.login(self.other)
        self.assertEqual(self.beat().json(), {"ok": False, "state": "inactive"})

    def test_a_malformed_profile_is_never_taken_for_the_own_account(self):
        self.login()
        for profile in ("", "abc", 0, [self.participant.pk]):
            with self.subTest(profile=profile):
                self.assertEqual(self.beat(profile=profile).json(), OTHER_ACCOUNT)

    def test_the_contest_ide_names_its_account(self):
        self.login()
        response = self.client.get(
            reverse("contest_ide", args=(self.contest.key, self.problem.code))
        )
        self.assertContains(
            response,
            'name="ide_profile" value="%d"' % self.participant.pk,
            count=1,
        )
        config = json.loads(
            re.search(
                r'<script id="strict-contest-config" type="application/json">(.*?)</script>',
                response.content.decode(),
                re.S,
            ).group(1)
        )
        self.assertEqual(config["profile"], self.participant.pk)
        self.assertIn("opened with another account", config["otherAccount"])
