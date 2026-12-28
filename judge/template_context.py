import re
from functools import partial

from django.conf import settings
from django.contrib.auth.context_processors import PermWrapper
from django.contrib.sites.shortcuts import get_current_site
from django.core.cache import cache
from django.utils.functional import SimpleLazyObject, new_method_proxy
from django.utils.translation import gettext

from .models import MiscConfig, NavigationBar, Profile
from judge.caching import cache_wrapper
from judge.utils.theme import get_appearance


class FixedSimpleLazyObject(SimpleLazyObject):
    if not hasattr(SimpleLazyObject, "__iter__"):
        __iter__ = new_method_proxy(iter)


def get_resource(request):
    use_https = settings.DMOJ_SSL
    if use_https == 1:
        scheme = "https" if request.is_secure() else "http"
    elif use_https > 1:
        scheme = "https"
    else:
        scheme = "http"

    appearance = get_appearance(request.session)
    return {
        "INLINE_JQUERY": settings.INLINE_JQUERY,
        "INLINE_FONTAWESOME": settings.INLINE_FONTAWESOME,
        "JQUERY_JS": settings.JQUERY_JS,
        "FONTAWESOME_CSS": settings.FONTAWESOME_CSS,
        "DMOJ_SCHEME": scheme,
        "DMOJ_CANONICAL": settings.DMOJ_CANONICAL,
        "appearance": appearance,
        "use_darkmode": appearance == "dark",
    }


def get_profile(request):
    if request.user.is_authenticated:
        return Profile.objects.get_or_create(user=request.user)[0]
    return None


def strict_contest(request):
    """Config for the proctoring script, or None when it should not load.

    Built server-side and emitted through json_script rather than interpolated
    into an inline <script>: the contest name and the i18n strings are user and
    translator data, and one unescaped quote in either would break the page for
    every contestant at once.
    """
    inactive = {"strict_contest_config": None, "strict_contest": False}
    participation = getattr(request, "participation", None)
    if participation is None or not participation.live:
        return inactive
    # A disqualified participation must never load the proctor script. If it
    # did, the script would beat, the server would answer "banned", and the page
    # would bounce -- the screen opening and closing forever.
    if participation.is_disqualified:
        return inactive
    contest = participation.contest
    if not contest.is_strict:
        return inactive

    from django.urls import reverse
    from django.utils.html import json_script

    from judge.utils.contest_strict import HEARTBEAT_INTERVAL

    entries = list(contest.contest_problems.values_list("problem__code", "quiz__code"))
    payload = {
        "key": contest.key,
        "name": contest.name,
        "eventUrl": reverse("contest_strict_event", args=(contest.key,)),
        "heartbeatUrl": reverse("contest_strict_heartbeat", args=(contest.key,)),
        "loginUrl": reverse("auth_login"),
        "contestUrl": reverse("contest_view", args=(contest.key,)),
        "problemsUrl": reverse("contest_problems", args=(contest.key,)),
        "heartbeatInterval": HEARTBEAT_INTERVAL,
        "graceSeconds": contest.strict_grace_seconds,
        "limit": contest.strict_violation_limit,
        "violations": participation.strict_violations,
        "autoban": contest.strict_autoban,
        "allowCopy": contest.strict_allow_copy,
        "allowPaste": contest.strict_allow_paste,
        "armed": participation.strict_armed_at is not None,
        # A18: locked-out contestants get the waiting panel instead of the
        # session, and the quiz pages of this contest are allowed in-contest
        # navigation.
        "locked": participation.strict_locked_at is not None,
        # The account this page belongs to. Every beat and event names it, so
        # that they never land on whoever signed in later in another tab.
        "profile": participation.user_id,
        "otherAccount": gettext(
            "This page was opened with another account. Sign in again with the original account; your code is kept."
        ),
        "problemCodes": [problem for problem, _ in entries if problem],
        "quizCodes": [quiz for _, quiz in entries if quiz],
    }
    return {
        "strict_contest_config": json_script(payload, "strict-contest-config"),
        "strict_contest": True,
    }


def comet_location(request):
    if request.is_secure():
        websocket = getattr(
            settings, "EVENT_DAEMON_PUBLIC_URL_SSL", settings.EVENT_DAEMON_PUBLIC_URL
        )
    else:
        websocket = settings.EVENT_DAEMON_PUBLIC_URL
    return {"EVENT_DAEMON_LOCATION": websocket}


# Every page renders the nav, so a bad value here blanks the navigation
# site-wide. navbar_update() dirties this on post_save/post_delete, but rows can
# also arrive without signals — a mysql-level restore, loaddata, bulk_create —
# and a value cached with timeout=None would then never be reconsidered. Bound
# it so any such state heals on its own; the query is 11 indexed rows.
NAV_BAR_CACHE_TIMEOUT = 300


# cache_falsy=False: an empty nav bar means the table has not been populated
# yet, not that the site has no navigation. Caching that empty result is what
# pinned a blank nav across every page until someone called .dirty() by hand.
@cache_wrapper(
    prefix="nb",
    timeout=NAV_BAR_CACHE_TIMEOUT,
    expected_type=list,
    cache_falsy=False,
)
def _nav_bar():
    # A list, not the QuerySet: callers only iterate it, and a pickled QuerySet
    # carries query state plus a Django version stamp that warns across upgrades.
    return list(NavigationBar.objects.all())


def __nav_tab(path):
    nav_bar_list = list(_nav_bar())
    nav_bar_dict = {nb.id: nb for nb in nav_bar_list}
    result = next((nb for nb in nav_bar_list if re.match(nb.regex, path)), None)
    if result:
        while result.parent_id:
            result = nav_bar_dict.get(result.parent_id)
        return result.key
    else:
        return []


def general_info(request):
    path = request.get_full_path()
    return {
        "nav_tab": FixedSimpleLazyObject(partial(__nav_tab, request.path)),
        "nav_bar": _nav_bar(),
        "LOGIN_RETURN_PATH": "" if path.startswith("/accounts/") else path,
        "perms": PermWrapper(request.user),
    }


def site(request):
    return {"site": get_current_site(request)}


class MiscConfigDict(dict):
    __slots__ = ("language", "site")

    def __init__(self, language="", domain=None):
        self.language = language
        self.site = domain
        super(MiscConfigDict, self).__init__()

    def __missing__(self, key):
        cache_key = "misc_config:%s:%s:%s" % (self.site, self.language, key)
        value = cache.get(cache_key)
        if value is None:
            keys = ["%s.%s" % (key, self.language), key] if self.language else [key]
            if self.site is not None:
                keys = ["%s:%s" % (self.site, key) for key in keys] + keys
            map = dict(
                MiscConfig.objects.values_list("key", "value").filter(key__in=keys)
            )
            for item in keys:
                if item in map:
                    value = map[item]
                    break
            else:
                value = ""
            cache.set(cache_key, value, 86400)
        self[key] = value
        return value


def misc_config(request):
    domain = get_current_site(request).domain
    return {
        "misc_config": MiscConfigDict(domain=domain),
        "i18n_config": MiscConfigDict(language=request.LANGUAGE_CODE, domain=domain),
    }


def site_name(request):
    return {
        "SITE_NAME": settings.SITE_NAME,
        "SITE_LONG_NAME": settings.SITE_LONG_NAME,
        "SITE_ADMIN_EMAIL": settings.SITE_ADMIN_EMAIL,
    }
