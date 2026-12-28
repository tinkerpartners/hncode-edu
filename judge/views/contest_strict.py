"""Endpoints and admin views for strict ("proctored") contests.

The two POST endpoints here are called by ``resources/contest-strict.js``. They
are the only writers of client-reported violations, and they treat everything
the browser sends as hostile: the action must be one of the client-reportable
ones, the reporter must actually hold a live participation in the contest they
name, and repeated reports of one physical event are collapsed so that a single
alt-tab costs one violation rather than three.
"""

import json
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.cache import cache
from django.db import transaction
from django.db.models import Count, Max, F, Q
from django.http import Http404, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST
from django.views.generic import ListView, View
from django.views.generic.detail import SingleObjectMixin

from judge.models import Contest, ContestParticipation, ContestViolationLog
from judge.utils.contest_strict import (
    HEARTBEAT_INTERVAL,
    MONITORING_GAP,
    is_strict_live,
    unlock_participation,
    record_violation,
    strict_state,
)
from judge.utils.ratelimit import get_client_ip, ratelimit
from judge.utils.views import TitleMixin, generic_message
from judge.views.contests import ContestMixin

__all__ = [
    "contest_strict_event",
    "contest_strict_heartbeat",
    "ContestViolationList",
    "ContestStrictUnban",
]

# Two events fired by one physical action land in the same bucket, and only the
# first one inside the window is counted. Alt-tabbing raises blur *and*
# visibilitychange *and* fullscreenchange; without this the first tab switch of
# any contest would immediately exhaust a limit of three.
COALESCE_BUCKETS = {
    ContestViolationLog.FULLSCREEN_EXIT: "focus",
    ContestViolationLog.FOCUS_LOST: "focus",
    ContestViolationLog.NAVIGATE_AWAY: "focus",
}
COALESCE_SECONDS = 3
NONCE_TTL = 60
# One UPDATE per this many seconds, however often the client beats.
HEARTBEAT_WRITE_THROTTLE = 10

INACTIVE = {"ok": False, "state": "inactive"}
LOGIN_REQUIRED = {"ok": False, "state": "login_required"}
OTHER_ACCOUNT = {"ok": False, "state": "other_account"}


def _is_other_account(request):
    """Whether the page reporting here was rendered for a different account.

    Another tab can sign in as someone else while a proctored page is open.
    That page must neither keep the new account's session alive nor count
    violations against it. Pages rendered before the field existed omit it.
    """
    payload = _payload(request)
    profile = payload.get("profile") if hasattr(payload, "get") else None
    return profile is not None and str(profile) != str(request.profile.pk)


def _resolve(request, key):
    """Return (contest, participation) or None when strict mode does not apply.

    A stale tab left open after the contest ended, a spectator, or a contest
    that had strict mode switched off mid-flight all land here, and all of them
    should make the client quietly disarm rather than error.
    """
    contest = get_object_or_404(Contest, key=key)
    if _is_other_account(request):
        return None
    participation = request.profile.current_contest
    if participation is None or participation.contest_id != contest.id:
        return None
    if not is_strict_live(participation) or participation.ended:
        return None
    return contest, participation


def _inactive_response(request, key):
    """Tell a disarmed client *why* it is disarmed.

    Disqualifying clears current_contest, so an open tab's next request looks
    exactly like "not in a contest" and the page would go quietly inert with no
    explanation. Distinguish the two, so the client can say what happened --
    this also covers an admin disqualifying someone mid-contest.

    A page of another account is told so instead: it must stay armed and keep
    asking, because its own account may sign in again.
    """
    if _is_other_account(request):
        return JsonResponse(OTHER_ACCOUNT)
    was_disqualified = ContestParticipation.objects.filter(
        contest__key=key,
        user=request.profile,
        is_disqualified=True,
    ).exists()
    if not was_disqualified:
        return JsonResponse(INACTIVE)
    return JsonResponse(
        {
            "ok": True,
            "banned": True,
            "violations": 0,
            "limit": 0,
            "redirect": reverse("contest_view", args=(key,)),
        }
    )


def _payload(request):
    if request.content_type == "application/json":
        try:
            return json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None
    return request.POST


@ratelimit(key="user", rate=settings.RL_STRICT_EVENT)
@require_POST
def contest_strict_event(request, contest):
    if not request.user.is_authenticated:
        return JsonResponse(LOGIN_REQUIRED, status=401)

    resolved = _resolve(request, contest)
    if resolved is None:
        return _inactive_response(request, contest)
    _contest, participation = resolved

    data = _payload(request)
    if data is None:
        return JsonResponse({"error": _("Invalid request data")}, status=400)

    action = (data.get("action") or "").strip()
    detail = data.get("detail") or ""
    nonce = (data.get("nonce") or "").strip()[:64]

    # The privilege boundary: auto_ban / admin_unban / strict_gap justify a ban
    # or clear one, so a browser must never be able to write them.
    if action not in ContestViolationLog.CLIENT_ACTIONS:
        return JsonResponse({"error": _("Unknown action")}, status=400)

    if participation.is_disqualified:
        return JsonResponse(
            dict(
                strict_state(participation),
                ok=True,
                redirect=reverse("contest_view", args=(_contest.key,)),
            )
        )
    if participation.strict_locked_at is not None:
        # Locked out: nothing further is counted until an administrator
        # unlocks them, which resets the session anyway.
        return JsonResponse(dict(strict_state(participation), ok=True))

    ip = get_client_ip(request)

    if action in (ContestViolationLog.SESSION_START, ContestViolationLog.RETURNED):
        now = timezone.now()
        fields = ["strict_last_seen"]
        participation.strict_last_seen = now
        if participation.strict_armed_at is None:
            participation.strict_armed_at = now
            fields.append("strict_armed_at")
        participation.save(update_fields=fields)
        # Coming back ends the exit that opened this bucket. Leaving again is a
        # new one, however soon: collapsed into the first, it would leave no
        # row for the grace period to be checked against.
        cache.delete("strict:last:%d:focus" % participation.id)
        ContestViolationLog.log_action(participation, action, detail=detail, ip=ip)
        return JsonResponse(dict(strict_state(participation), ok=True))

    # Retry of a request we already handled (the client retries on network
    # failure, and beforeunload reports can arrive twice).
    if nonce:
        nonce_key = "strict:nonce:%d:%s" % (participation.id, nonce)
        if not cache.add(nonce_key, 1, NONCE_TTL):
            return JsonResponse(dict(strict_state(participation), ok=True))

    bucket = COALESCE_BUCKETS.get(action)
    if bucket is not None:
        bucket_key = "strict:last:%d:%s" % (participation.id, bucket)
        if not cache.add(bucket_key, 1, COALESCE_SECONDS):
            return JsonResponse(dict(strict_state(participation), ok=True))

    force_ban = False
    if action == ContestViolationLog.GRACE_EXPIRED:
        # Only honour "my countdown ran out" if the server can independently see
        # the exit that started it. Otherwise a bug -- or a tampered client --
        # could disqualify someone who never left.
        deadline = timezone.now() - timedelta(
            seconds=max(_contest.strict_grace_seconds - 2, 1)
        )
        latest = (
            participation.violations.filter(
                action__in=(
                    ContestViolationLog.FULLSCREEN_EXIT,
                    ContestViolationLog.FOCUS_LOST,
                    ContestViolationLog.SESSION_START,
                    ContestViolationLog.RETURNED,
                )
            )
            .order_by("-created", "-pk")
            .values_list("action", "created")
            .first()
        )
        if latest:
            action_name, created = latest
            force_ban = (
                action_name
                in (ContestViolationLog.FULLSCREEN_EXIT, ContestViolationLog.FOCUS_LOST)
                and created <= deadline
            )

    state = record_violation(
        participation, action, detail=detail, ip=ip, force_ban=force_ban
    )
    if state["banned"]:
        state["redirect"] = reverse("contest_view", args=(_contest.key,))
    state["ok"] = True
    return JsonResponse(state)


@ratelimit(key="user", rate=settings.RL_STRICT_HEARTBEAT)
@require_POST
def contest_strict_heartbeat(request, contest):
    if not request.user.is_authenticated:
        return JsonResponse(LOGIN_REQUIRED, status=401)

    resolved = _resolve(request, contest)
    if resolved is None:
        return _inactive_response(request, contest)
    _contest, participation = resolved

    if participation.is_disqualified:
        return JsonResponse(
            dict(
                strict_state(participation),
                ok=True,
                redirect=reverse("contest_view", args=(_contest.key,)),
            )
        )
    if (
        participation.strict_locked_at is not None
        or participation.strict_armed_at is None
    ):
        # Polling can observe a lock or reset without keeping the session alive.
        return JsonResponse(
            dict(strict_state(participation), ok=True, interval=HEARTBEAT_INTERVAL)
        )

    now = timezone.now()
    ip = get_client_ip(request)
    previous = participation.strict_last_seen

    payload = _payload(request) or {}
    fullscreen = payload.get("fullscreen")
    # Form-encoded callers send the string "false", which is truthy in Python
    # and would silently defeat the gate.
    if isinstance(fullscreen, str):
        fullscreen = fullscreen.lower() in ("1", "true", "on", "yes")

    # Two things the server can see that the client would never volunteer: the
    # script having been gone for a while, and the session moving to a different
    # address. Neither is counted -- flaky wifi and mobile NAT handoff both
    # produce them innocently -- but both belong in the ledger. A page left
    # outside fullscreen keeps beating without ending the gap, so a gap gets one
    # row when it is noticed and one with its full length when it ends.
    if (
        previous is not None
        and (now - previous) > timedelta(seconds=MONITORING_GAP)
        and (
            fullscreen
            or not participation.violations.filter(
                action=ContestViolationLog.STRICT_GAP, created__gt=previous
            ).exists()
        )
    ):
        ContestViolationLog.log_action(
            participation,
            ContestViolationLog.STRICT_GAP,
            detail=_("No heartbeat for %(seconds)d seconds")
            % {"seconds": int((now - previous).total_seconds())},
            ip=ip,
        )

    if ip and ip != "unknown":
        last_ip = (
            participation.violations.exclude(ip=None)
            .order_by("-created")
            .values_list("ip", flat=True)
            .first()
        )
        if last_ip and last_ip != ip:
            ContestViolationLog.log_action(
                participation,
                ContestViolationLog.IP_CHANGE,
                detail=_("%(old)s to %(new)s") % {"old": last_ip, "new": ip},
                ip=ip,
            )

    # A beat only keeps the session alive while the page is actually in
    # fullscreen. Otherwise exiting and reloading would dodge the grace
    # countdown for free while the heartbeat quietly preserved the right to
    # submit; now the invariant is simply "submitting needs a recent fullscreen
    # heartbeat". Re-arming writes strict_last_seen directly, so returning
    # legitimately restores it at once.
    if not fullscreen:
        return JsonResponse(
            dict(strict_state(participation), ok=True, interval=HEARTBEAT_INTERVAL)
        )

    throttle_key = "strict:beat:%d" % participation.id
    if cache.add(throttle_key, 1, HEARTBEAT_WRITE_THROTTLE):
        participation.strict_last_seen = now
        participation.save(update_fields=["strict_last_seen"])

    return JsonResponse(
        dict(strict_state(participation), ok=True, interval=HEARTBEAT_INTERVAL)
    )


class ContestStrictAdminMixin(LoginRequiredMixin, ContestMixin):
    """Same permission as the rankings-page disqualify button."""

    def get_object(self, queryset=None):
        # Resolve directly rather than through ContestMixin: on the list view
        # get_queryset() returns violation rows, so the inherited
        # SingleObjectMixin lookup would search the wrong model.
        return get_object_or_404(Contest, key=self.kwargs[self.slug_url_kwarg])

    def dispatch(self, request, *args, **kwargs):
        # Not raise Http404: ContestMixin.dispatch catches that and renders a
        # friendly "no such contest" page with status 200, which would turn a
        # denied permission into an apparent success.
        if request.user.is_authenticated:
            contest = Contest.objects.filter(
                key=kwargs.get(self.slug_url_kwarg)
            ).first()
            if contest is not None and not contest.is_editable_by(request.user):
                return generic_message(
                    request,
                    _("Permission denied"),
                    _("You do not have permission to manage this contest."),
                    status=403,
                )
        return super().dispatch(request, *args, **kwargs)


class ContestViolationList(
    ContestStrictAdminMixin, TitleMixin, SingleObjectMixin, ListView
):
    template_name = "contest/violations.html"
    context_object_name = None
    paginate_by = 50

    def get(self, request, *args, **kwargs):
        self.object = self.get_object()
        return super().get(request, *args, **kwargs)

    def get_title(self):
        return _("Strict mode violations for %s") % self.object.name

    def get_queryset(self):
        queryset = self.object.violation_logs.select_related(
            "participation__user__user", "moderator__user"
        )
        user = self.request.GET.get("user")
        if user:
            queryset = queryset.filter(participation__user__user__username=user)
        action = self.request.GET.get("action")
        if action:
            queryset = queryset.filter(action=action)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        summary = (
            self.object.users.filter(
                Q(strict_violations__gt=0) | Q(strict_locked_at__isnull=False)
            )
            .select_related("user__user")
            .order_by(F("strict_locked_at").desc(nulls_last=True), "-strict_violations")
        )
        counts = dict(
            self.object.violation_logs.values_list("participation")
            .annotate(n=Count("id"))
            .values_list("participation", "n")
        )
        last_events = dict(
            self.object.violation_logs.values_list("participation")
            .annotate(last=Max("created"))
            .values_list("participation", "last")
        )
        context["summary"] = [
            {
                "participation": p,
                "events": counts.get(p.id, 0),
                "last_event": last_events.get(p.id),
            }
            for p in summary
        ]
        context["filter_user"] = self.request.GET.get("user", "")
        context["filter_action"] = self.request.GET.get("action", "")
        context["violation_actions"] = ContestViolationLog.ACTIONS
        context["page_type"] = "violations"
        context["locked_count"] = self.object.users.filter(
            strict_locked_at__isnull=False
        ).count()

        # Not paginate_query_context(): it drops ?user=, which is one of our
        # filters, so paging a filtered log would silently widen it.
        query = self.request.GET.copy()
        query.setlist("page", [])
        query = query.urlencode()
        path = self.request.path
        if query:
            context["page_prefix"] = "%s?%s&page=" % (path, query)
            context["first_page_href"] = "%s?%s" % (path, query)
        else:
            context["page_prefix"] = "%s?page=" % path
            context["first_page_href"] = path
        return context


class ContestStrictUnban(ContestStrictAdminMixin, SingleObjectMixin, View):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        log_url = reverse("contest_strict_violations", args=(self.object.key,))
        try:
            participation = self.object.users.select_for_update().get(
                pk=request.POST.get("participation")
            )
        except ContestParticipation.DoesNotExist:
            raise Http404()

        # The button says what the proctor saw. If the participant has changed
        # since, acting on the new state could undo a colleague's decision (an
        # "Unlock" lifting a disqualification), so ask them to look again.
        operation = request.POST.get("operation")
        if operation and operation != participation.strict_operation:
            messages.warning(
                request,
                _(
                    "Nothing was changed: %(user)s's status is different from what "
                    "the page showed. Check it below, then try again."
                )
                % {"user": participation.user.username},
            )
            return HttpResponseRedirect(log_url)

        reason = request.POST.get("reason", "")
        if (
            participation.strict_locked_at is not None
            and not participation.is_disqualified
        ):
            # A18: the usual case now -- let a locked-out contestant back in.
            unlock_participation(participation, request.profile, reason)
        elif participation.is_disqualified:
            # set_disqualified(False) is what clears banned_users *and* resets
            # the strict counter, so the participant does not come back already
            # at the limit.
            participation.set_disqualified(False)
            ContestViolationLog.log_action(
                participation,
                ContestViolationLog.ADMIN_UNBAN,
                detail=reason,
                is_automated=False,
                moderator=request.profile,
            )
        else:
            # The "Reset counter" button is also available during an active
            # fullscreen session. Preserve its current arm and heartbeat.
            participation.strict_violations = 0
            participation.save(update_fields=["strict_violations"])
            ContestViolationLog.log_action(
                participation,
                ContestViolationLog.ADMIN_RESET_COUNTER,
                detail=reason,
                is_automated=False,
                moderator=request.profile,
            )
        return HttpResponseRedirect(log_url)
