# Local patches against `LQDJudge/online-judge`

This repository is **not** a GitHub fork. It is a standalone repo carrying the full upstream
history plus the HNCode patches on top. Upstream is a second git remote:

```
origin    git@github.com:tinkerpartners/hncode-edu.git # this repo; branch `main` = deployed
upstream  https://github.com/LQDJudge/online-judge.git # branch `master`; never checked out
```

Every entry below is a **deliberate divergence that must survive an upstream merge**. When
`git merge upstream/master` conflicts in one of these files, keep our side of the change
described here and take upstream's side everywhere else.

`main` is protected, so a sync lands via pull request — and **must be merged with a merge
commit, never squashed or rebased**, or the merge base recorded against `upstream/master` is
lost and the next sync conflicts across the whole tree. See `deploy/README.md`.

Base commit: `dbd4d360` ("Prevent Unicode username spoofing").

---

## 1. Course-enrolled access to private problems

**Files:** `judge/models/problem.py` (`Problem.is_accessible_by`)

Upstream grants problem access only to public problems, editors, testers, and users inside a
contest containing the problem. The AlgoMaster fork additionally grants access when the user
is enrolled in a course whose lesson contains the problem. Without this, **every** private
(`is_public=0`) problem assigned through a course lesson 404s for the students it was
assigned to.

We use `Course.get_accessible_courses(user.profile)`, which upstream already provides. The
fork also had a `requires_giftcode`/`CourseGiftcode` branch; that model does not exist
upstream and is intentionally **not** ported.

**Conflict risk:** medium — any upstream refactor of `is_accessible_by` collides.

## 2. PDF statements served from problem data storage (EFS)

**Files:** `judge/models/problem.py` (`pdf_description` field),
`judge/views/problem.py` (`ProblemPdfDescriptionView.get`),
migration `0262_alter_contest_format_name_and_more`

All 2680 problems with a `pdf_description` store it in fork format `<code>/<file>`, and the
file physically lives on EFS at `/mnt/efs/problems/<code>/`, never in media. Upstream
declares the field against default media storage and serves it with `serve_file_inline`,
which redirects to `storage.base_url` (= `MEDIA_URL`) and 404s.

We declare `storage=problem_data_storage, upload_to=problem_directory_file` and read the file
directly from its storage rather than redirecting.

**Conflict risk:** medium — watch for upstream changing `serve_file_inline` or the field.

## 3. AMOJ and VNOJ contest formats

**Files:** `judge/contest_format/amoj.py`, `judge/contest_format/vnoj.py` (both new),
`judge/contest_format/__init__.py` (two import lines)

HNCode contests carried over from the fork use the `amoj` and `vnoj` format modules, which
upstream does not ship. Without them every grading-end raises `KeyError` on the
`contest_format.formats` lookup, which silently leaves contest scores at 0.

**Conflict risk:** low — but `__init__.py` is a short file upstream edits whenever it adds a
format, so expect the occasional trivial conflict on the import block.

## 4. Underscores allowed in codes and slugs

**Files:** `judge/models/{problem,contest,quiz,course}.py`, `judge/forms.py`
(`ProblemCloneForm`, `ContestCloneForm`), `judge/views/quiz_import.py`,
`templates/quiz/import.html`, migrations `0261`, `0263`, `0264`, `0265`

Migrated content uses underscores in identifiers (e.g. contest key `26c104_kiemtra01`), which
upstream rejects with `^[a-z0-9]+$`. We relax to `^[a-z0-9_]+$` (and `^[-a-zA-Z0-9_]+$` for
course slugs). `Problem.code` is also widened from 30 to 50 characters.

**This one is load-bearing: reverting it makes existing rows fail validation.**

**Conflict risk:** low — but the change spans 7 files, so grep for `a-z0-9` after any merge to
confirm none reverted.

## 5. `ContestForm.clean` add-form crash

**Files:** `judge/admin/contest.py`

`clean()` unconditionally ran
`cleaned_data["banned_users"].filter(current_contest__contest=self.instance)`. On an *add*,
`self.instance` has no pk, so the related filter raises
`ValueError: Model instances passed to related filters must be saved`. It also never returned
`cleaned_data` and indexed it directly (`KeyError` if the field fails validation).

**This is a genuine upstream bug, not an HNCode-specific need.** It is still present in
upstream master and is a **good candidate to submit upstream as a PR**, which would
permanently remove this entry from the list.

**Conflict risk:** low.

## 6. `/about/` as an editable flatpage

**Files:** `dmoj/urls.py`

`/about/` was a hardcoded view plus template showing stale LQDOJ boilerplate, so editing it
needed a code deploy. The route now points at `django.contrib.flatpages.views.flatpage` while
keeping the URL name `about` (the nav tab resolves `url("about")`). Content is edited in the
admin under Flat Pages.

The old `judge/views/about.py` and `templates/about/about.html` are now dead for this route
and are left untouched, so upstream changes to them merge harmlessly.

**Conflict risk:** low — but `dmoj/urls.py` is large and frequently edited upstream.

## 7. Branding

**Files:** `resources/icons/*`, `templates/base.html`, `templates/site-logo-fragment.html`,
`templates/home.html`, `templates/task_status.html`, `templates/recent-organization.html`,
`templates/chat/{online_status,user_online_status}.html`,
`templates/home/feed-{courses,groups}-card.html`, `templates/organization/list.html`

HNCode logo, favicon/PWA icon set, manifests and default group avatar replace the LQDOJ
originals. `base.html` also links the sized apple-touch and mstile icons that upstream
references but never shipped.

**Cloudflare edge-caches `/static/` for 4 hours and no purge token exists on the droplet**, so
asset references carry `?v=` cache-busting tokens. Current tokens: favicons `20260719e`,
`icons/icon.svg` `20260719d`, nav logo `20260719`. **Bump the token whenever an asset is
swapped**, or the edge keeps serving the old bytes.

**Conflict risk:** high on `templates/base.html` (upstream edits `<head>` often). Binary icon
conflicts always resolve to "keep ours".

## 8. `course.css` in the style build

**Files:** `make_style.sh`

`course.css` compiled to `sass_processed/` but was missing from the postcss `FILES` list, so it
never reached `resources/` and `collectstatic` never saw it — `/static/course.css` 404d.

**Conflict risk:** low.

## 9. `BestSubmission` ranks by test-case ratio, not normalized points

**Files:** `judge/models/submission.py` (`best_submission_order_annotations`,
`BEST_SUBMISSION_ORDER`, `BestSubmission.recalculate_for_user_problem`, `BestSubmission.save`),
`judge/views/course.py` (`bulk_max_case_points_per_problem` hidden-result fallback)

Upstream picks the best submission for a (user, problem) pair with
`.order_by("-points", "-date")`. `Submission.points` is the **normalized problem score**
(`case_points / case_total * problem.points` when partial, `problem.points` on AC else `0`), but
every reader of `judge_bestsubmission` consumes the **test-case ratio**: lesson grades render
`points / case_total * lesson_problem.score` and `user_completed_ids` tests
`points >= case_total`. Ranking by one metric and reading another diverges in two ways:

- **Editing `Problem.points` after judging** leaves older rows carrying the old normalized score.
  HNCode bulk-changed 632 problems from `points=100` to `points=1`, after which a `3/10` WA judged
  before the change (`points=30`) outranked a `10/10` AC judged after it (`points=1`) — solved
  problems rendered as 30%.
- **On a non-partial problem** every non-AC submission has `points=0`, so `-points, -date`
  collapses to "the most recent submission" and a student's grade **drops when they resubmit
  something worse**.

689 of 179,055 rows were wrong when this was found; 685 of them sat inside course lessons.

We order by `-case_ratio, -has_cases, -points, -date, -id`, where `case_ratio` is
`case_points / case_total` guarded by `CASE WHEN case_total > 0` so a zero-case row never divides
by zero and never displaces a graded run (`case_total=0` is filtered out downstream, which would
erase the pair from the grades page). Ratio ordering **still defends against rescaled test data**,
which is why upstream reached for `-points`: after `case_total` goes `1000 -> 12`, an un-rejudged
WA at `750/1000 = 0.75` still loses to a fresh AC at `12/12 = 1.00`, because both are compared as
fractions of their own scale. `-points` survives as a tie-break so a true AC beats a
100%-of-cases non-AC on a non-partial problem.

`judge/views/course.py` carries a **second copy** of the same ranking, used when a student's best
submission belongs to a contest with hidden results; both call sites share
`best_submission_order_annotations()` / `BEST_SUBMISSION_ORDER` so they cannot drift apart.
`BestSubmission.save()` also had to start watching `case_total` — it only fired the lesson-grade
trigger on a `points` change, so a best submission moving to a differently-scaled run changed the
grade silently. Regression tests live in
`judge/tests/test_course_prerequisites.py::BestSubmissionModelTest`.

**This is a genuine upstream bug, not an HNCode-specific need.** It is still present in upstream
master and is a **good candidate to submit upstream as a PR**, which would permanently remove this
entry from the list — like patch 5.

**Conflict risk:** low on `judge/models/submission.py` — upstream rarely touches
`recalculate_for_user_problem`. Medium on `judge/views/course.py`, which is large and edited
upstream; the conflict, if any, is the one `order_by` call.

## 10. `websocket/config.js` is untracked

**Files:** `.gitignore`, `deploy/websocket-config.js.example`, and the *removal* of
`websocket/config.js` from the index

Upstream tracks `websocket/config.js` with the placeholder token `backend_auth_token: 'lqdoj'`.
The live file on the server carries the real `EVENT_DAEMON_KEY`, so for months it sat as an
**uncommitted working-tree edit** — the last un-version-controlled divergence on the droplet,
and one that a stray `git checkout .` would have silently replaced with the placeholder.

Committing the real value is not an option: **this repository is public.** So the file follows
the same convention as `dmoj/local_settings.py` — gitignored, with a `CHANGEME` template in
`deploy/`. The token was verified never to have been committed (`git log --all -S<token>` is
empty), so it did **not** need rotating.

`backend_auth_token` must equal `EVENT_DAEMON_KEY` in `dmoj/local_settings.py`. When they
disagree the site cannot authenticate to the event daemon and every live update — submission
status, contest scoreboard, chat — stops arriving, with no error on the page.

Deploying this entry needs a one-time backup/restore of the live file, because the commit
deletes a file the server has modified; see `deploy/README.md`.

**Conflict risk:** low — but an upstream merge that edits `websocket/config.js` will report it
as deleted-by-us. Keep our side (deleted) and port any upstream change into
`deploy/websocket-config.js.example` and the live file by hand.

## 11. "All" tabs on the course and group lists

**Files:** `judge/models/course.py` (`Course.get_visible_courses`),
`judge/views/course.py` (`CourseList.get_queryset`),
`judge/views/organization.py` (`OrganizationList.get_queryset`),
`templates/course/list_left_sidebar.html`, `templates/course/list.html`,
`templates/organization/list.html`, `locale/vi/LC_MESSAGES/django.po`

Upstream's course sidebar offers only "My Courses" / "Join Courses", and its group list only
Communities / Mine / Public / Private / Blocked — there is no way to browse everything at
once. We add a `?tab=all` to both lists and link both from the courses sidebar ("All Courses",
"All Groups").

`Course.get_visible_courses(profile)` is ours: public non-org courses, public courses of the
viewer's organizations, and the courses they are enrolled in; everything for superusers.
Private and org-scoped courses stay hidden from outsiders — do not "simplify" it to
`Course.objects.all()`.

Both list templates dispatch on `current_tab` per block, so the tab needs a render block **and**
— for groups — a branch in the `org_list` macro, otherwise the fallback branch (written for
`blocked`) shows an "Unblock" button on every group.

**Conflict risk:** low for the model/view hunks; medium in `templates/organization/list.html`,
which upstream edits fairly often.

## 12. Course list as a card grid

**Files:** `resources/course.scss` (`.course-list-page`), `judge/views/course.py`
(`CourseList.paginate_by`), the nine templates linking `course.css`

Upstream renders `/courses/` as a single column of wide horizontal rows, next to a groups list
that is a 3-across card grid. We restyle `.course-list-page` to match `.organization-container`:
three cards per row at ≥800px, two below, one below 480px — deliberately the same breakpoints
as `.organization-card`, so changing one list's grid means changing the other's too.

`paginate_by` is **9**, not upstream's 10, so a desktop page is a full 3×3.

`course.css` is generated (`make_style.sh` → gitignored `resources/course.css`) and is **not**
content-hashed, while Cloudflare caches `/static/` for 4 h. The `<link>` tags therefore carry a
`?v=` token — currently `20261201a`. **Bump it whenever `course.scss` changes**, or the edit is
invisible behind the edge cache for four hours.

The card chrome is copied from `.organization-card` on purpose — white card, 1px `#ddd`
border, 8px radius, `0 2px 4px` shadow, centred text, 1em padding, `translateY(-5px)` on
hover, cover image `#f0f0f0` at 150px/120px. Keep the two in step.

**Trap:** the generic `.course-list .course-item` / `.course-image` block at the top of
`course.scss` matches the same elements at **equal specificity**, so only source order decides
and every property it sets must be restated in `.course-list-page`. The first cut of this patch
missed `margin-right: 20px` on `.course-image`, which pushed the full-width cover 20px past the
card's right edge (and `margin-bottom`/`box-shadow` on the card leaked the same way).

**Conflict risk:** medium in `course.scss` — the hunk rewrites a block upstream also touches.

## 13. Submit form inline on the problem page

**Files:** `templates/problem/submit-form.html` and
`templates/problem/submit-form-media-js.html` (both new),
`templates/problem/submit.html`, `templates/problem/problem.html`,
`judge/views/problem.py` (`get_submit_judge_choices`, `get_problem_submit_context`,
`problem_submit`, `ProblemDetail.get_context_data`), `resources/problem.scss`
(`.problem-submit-section`)

Upstream only renders the submit form on its own page, `/problem/<code>/submit`. We render the
same form a second time inside `#content-left` on the problem detail page, so a solution can be
submitted while the statement is still on screen. The sidebar's Submit button is left alone: it
still links to `/problem/<code>/submit`. An earlier revision of this patch repointed it at an
in-page `#submit-form` anchor, which removed the only route to the dedicated page — the inline
form is an addition, not a replacement. `test_sidebar_button_still_links_to_the_submit_page`
pins this.

The form markup and its JS were **lifted verbatim out of `submit.html` into the two new
partials**, which both pages now include — there is no second copy to keep in step, and
upstream changes to the submit form land in one place. `submit.html` is reduced to three
`{% include %}`s. Two context knobs distinguish the callers:

- `submit_form_action` — `""` on the submit page (post back to itself, so form errors
  re-render there), `url('problem_submit', code)` inline.
- `submit_form_autofocus` — the ace editor grabs focus on the submit page only; on the problem
  page that would scroll the statement out of view on load.

The context both pages need is built by `get_problem_submit_context()`. Note it renames the
template variable `form` → `submit_form`: the problem page already carries `comment_form`, and
a bare `form` there is too easy to collide with.

`ProblemDetail` renders the section only for authenticated users (`show_inline_submit`);
`problem_submit` is `@login_required`, so anonymous visitors keep the link-out. **Submissions
are still created only by `problem_submit`** — the inline form is a POST target, not a second
code path. An invalid inline submission therefore re-renders the standalone submit page with
its errors, which is the intended fallback.

**Trap:** style the section by its class, not by `#submit-form`. That id is only the anchor
target, and `templates/quiz/take.html` and `templates/user/import/index.html` already use it
for unrelated forms — `problem.scss` is in the global `style.css` bundle, so an id rule would
leak onto those pages.

**Conflict risk:** medium — `submit.html` is now a shell, so any upstream edit to the form or
its JS conflicts. Resolve by applying upstream's change to the partial, not by restoring the
inline markup. Low in `problem.html` (additive blocks only).

---

## 14. `update_stats` must not re-run the non-public points cap

**Files:** `judge/models/problem.py` (`Problem.update_stats`),
`judge/tests/test_problem_update_stats.py` (new)

Upstream commit `b3841ac2` caps `points` to 1 in `Problem.save()` for non-public /
org-private problems unless the saving code sets `_bypass_points_cap` (the admin and the
problem edit view set it for superusers). But `Problem.update_stats()` ends with a **full
`self.save()`** on a fresh instance that never sets the flag — and the bridge queues
`update_problem_stats` after **every graded submission** (`judge/bridge/judge_handler.py`).
Net effect upstream: any submission to a non-public problem silently resets its points to 1,
no matter who set them; no revision is recorded, so it looks like a phantom background reset
(GitHub issue #51, problem `phanloai`).

Our change: `update_stats` saves with `update_fields=["user_count", "ac_rate"]` — only the
fields it computed.

Later change: the cap no longer lowers points that are already stored. Without
`_bypass_points_cap`, a save of a non-public problem cannot raise `points` above
`max(stored points, 1)`, so a value set by a superuser survives edits by authors, curators and
staff. `rescore_problem` also refreshes `user_count` and `ac_rate`, which compare submission
points with problem points. Covered by `judge/tests/test_problem_points_kept.py`.

**Conflict risk:** low — one line in `update_stats`. On conflict, keep the
`update_fields=[...]` form; if upstream has meanwhile fixed the same bug (worth reporting to
them), take upstream and drop this entry.

## 15. Per-site theming (blue+gold redesign) and navbar v3

**Files:** `resources/{vars,base,blog,widgets}.scss`, `resources/markdown.css`,
`resources/darkmode{,.min}.css`, `make_style.sh`, `.docker/dev-local/docker-entrypoint.sh`,
`templates/base.html`, `templates/blog/content.html`, `templates/home/feed-post-inner.html`,
`templates/top-users.html`, `templates/contests-countdown.html`

Two-color per-site theming: `$theme_color` **and** `$accent_color` live in the gitignored
`resources/_site_theme.scss` (the accent stub defaults to `$theme_color`; both build scripts
append missing variables to older stubs — a missing variable is a hard Sass compile error).
`base.scss` bridges the palette into CSS custom properties on `:root`; `markdown.css` declares
its defaults on `:where(:root)` (zero specificity) so the bridge wins regardless of stylesheet
load order. Hardcoded oranges/maroons/blues were ported to tokens.

The navbar has **three variants** selected by per-site `misc_config` rows checked in this
order: `nav_icon_text_menu` (v3: white bar, icon + label via the shared `nav_fa()` macro,
accent underline, user chip) → `nav_text_menu` (theme-colored text bar, pairs with
`$nav_redesign: true`) → legacy icon squares. v3 CSS is compiled unconditionally (`.nav-v3`
scope) and expects `$nav_redesign: false`. Homepage feed cards are borderless rounded
`.blog-box` cards; `blog/content.html` includes `home/feed-post-inner.html` (single card
markup); sidebar widgets use `ranked-list` / `sidebox-footer-link` classes.

`resources/darkmode{,.min}.css` is a DarkReader snapshot of the **blue+gold hncode build**
(regenerate with `darkmode_generator/generate_darkmode.js` against a server running the target
palette after any recolor). The browser-chrome meta color reads the per-site
`misc_config.meta_theme_color` row.

**Conflict risk:** high on `templates/base.html` (whole nav block is rewritten) and
`resources/base.scss`; medium on `blog.scss`/`widgets.scss`. Resolution intent: keep ours,
re-apply upstream's functional additions inside whichever nav variant they target. Binary-ish
`darkmode*.css` conflicts: regenerate rather than merge.

## 16. `set_disqualified` clears strict-mode state on un-disqualify

**Files:** `judge/models/contest.py` (`ContestParticipation.set_disqualified`, plus the new
`reset_strict_session`)

Strict ("proctored") contests auto-disqualify a participant once
`ContestParticipation.strict_violations` reaches `Contest.strict_violation_limit`. There are
three ways an admin reverses that — the rankings-tab un-disqualify icon
(`ContestParticipationDisqualify`), `ContestParticipationAdmin.save_model`, and the
Violations tab's unban button — and **all three must also zero the counter**. Otherwise the
participant rejoins already at the limit and is re-banned by their next tab switch, which
reads as "unban is broken".

Rather than patch three call sites, the reset lives in the `else:` branch of upstream's
`set_disqualified` (the branch that already does `banned_users.remove`), so every present and
future unban path inherits it.

**Conflict risk:** low — one call appended to an existing `else:` branch. On conflict, keep
upstream's body and re-append `self.reset_strict_session()`. If strict mode is ever removed,
delete this call and `reset_strict_session` together.

---

## 17. Activation email: no reply-to-activate, and a scheme-correct link

**Files:** `templates/registration/activation_email.txt`,
`templates/registration/activation_email.html`, `locale/vi/LC_MESSAGES/django.po`

Upstream's activation email ends with "Alternatively, you can reply to this message to
activate your account", which works only with upstream's inbound Mailgun webhook
(`judge/views/mailgun.py`, gated on `MAILGUN_ACCESS_KEY`). Neither site sets that key, mail
is sent from a `no-reply@` address at an Amazon SES identity, and `hncode.edu.vn` publishes
no inbound MX at all — so a user who follows that instruction gets a bounce and never
activates. The line is replaced with a "this address is unmonitored" notice, and the
Vietnamese `msgstr` is replaced alongside it (the site's default language is Vietnamese, so
an untranslated string here is visible to nearly every user).

The same template also hardcoded `http://` for the activation URL while its HTML sibling
derived the scheme from the request, so the plaintext half of every activation mail shipped
an `http` link. It now uses the same `request.is_secure()` expression as
`activation_email.html`. Note this deliberately does **not** use the `{{ DMOJ_SCHEME }}`
template variable that `base.html` uses: that variable comes from the `get_resource` context
processor and is derived from `settings.DMOJ_SSL`, which is `0` on both production boxes, so
it renders `http`. It is unrelated to the `DMOJ_SCHEME` *setting* in `local_settings.py`,
which is `"https"` — two different things sharing a name.

`compilemessages -l vi` must run on the box after this ships — the deploy runbook does not
include it, and the `.mo` is not in git.

**Conflict risk:** low — a trailing block in two leaf templates. On conflict, take upstream's
body and re-delete the reply-to-activate paragraph. If inbound Mailgun activation is ever
enabled, revert this patch instead of working around it.

---

## 18. Canonical and `og:url` tags must fall back to the site domain

**Files:** `templates/base.html` (`og:url` and `rel="canonical"`)

Upstream writes `{{ DMOJ_CANONICAL|default(site.domain) }}`. Jinja's `default` filter only
substitutes when a variable is **undefined**, not when it is falsy, and `DMOJ_CANONICAL`
is defined as `""` in `dmoj/settings.py`. The fallback therefore never fired and both live
sites served `<link rel="canonical" href="http:///">` — no host at all — on every page.
Fixed by passing the filter's second argument: `default(site.domain, true)`.

The `http` half of that same URL is not a template bug: the `DMOJ_SCHEME` template variable
comes from `get_resource` in `judge/template_context.py`, which derives it from
`settings.DMOJ_SSL` (0 = http, 1 = follow the request, >1 = https). Both boxes shipped with
`DMOJ_SSL = 0`. That is fixed in `local_settings.py` per box, not here — see
`deploy/local_settings.py.example`. Note `settings.DMOJ_SCHEME` is **read by nothing** in
Django despite being set on both boxes; it is not the same thing as the template variable.

**Conflict risk:** low — two attribute values in the `<head>`. On conflict, keep upstream's
markup and re-add the `, true` argument. If upstream ever starts setting a non-empty
`DMOJ_CANONICAL` by default, this patch becomes harmless rather than wrong.

---

## 19. Organization admin list must not join on the registrant

**Files:** `judge/admin/organization.py`, `judge/models/profile.py` (`Organization.registrant`),
`judge/migrations/0274_organization_registrant_set_null.py`,
`judge/tests/test_admin_organization_changelist.py`

`Organization.registrant` is a non-nullable FK to `Profile`, and hncode.edu.vn carries ~700
organizations (of ~2,200) whose `registrant_id` points at a Profile row that does not exist,
although the FK constraint is in place (the data was loaded with constraint checks off). Upstream lists `registrant`
in `list_display`, so Django's changelist `select_related()`s it: an INNER JOIN that silently
drops those rows from every page slice while `paginator.count` (no join) still counts them.
Result: pages 1–14 full, page 15 short, pages 16–22 empty (issue #97 / #3).

The patch replaces the column with `registrant_name`, read from a correlated-subquery
annotation (`registrant_username`, NULL when the Profile is gone), sets
`list_select_related = ()` so nothing re-introduces the join, adds a `RegistrantStateFilter`
(exists / deleted) so the dangling rows can be found and cleaned up, and pins the ordering
to `("-creation_date", "-id")`.

**Where the dangling rows came from** (investigated 2026-10-12 on a fresh copy of Green):
Green's profile ids run 1–5400, but the 700 orphan registrant ids run up to 223650 and the
orphan organizations were all created between 2021-09 and 2025-04-10. They are almost certainly LQDOJ
organizations that arrived with the imported LQDOJ data while their registrants' accounts did
not. They still carry ~3,000 problems and ~4,000 contest links, so they are **kept**.
(The ~340 organizations that did disappear were deleted through the admin on 2026-07-19.)

**Model change, migration `0274`:** `registrant` is now `null=True, on_delete=SET_NULL`
(still required in forms). Under `CASCADE`, an ORM delete of one user removed every
organization they registered. A plain `AlterField` cannot be applied on Green because the
re-created FK constraint would reject the 700 dangling ids, so `0274` drops the constraint,
NULLs every `registrant_id` with no Profile row, then re-adds the constraint. That **discards
the original LQDOJ ids**: snapshot them before migrating a production box —

```sql
SELECT o.id, o.slug, o.name, o.registrant_id, o.creation_date FROM judge_organization o
LEFT JOIN judge_profile p ON p.id = o.registrant_id WHERE p.id IS NULL ORDER BY o.id;
```

Reversing past `0274` fails while any organization has a NULL registrant; that is intended.

**Conflict risk:** low–medium — upstream touches `OrganizationAdmin` rarely. On conflict keep
upstream's fields and re-apply: the annotation in `get_queryset`, `registrant_name` in place
of `registrant` in `list_display`, `list_select_related = ()`, the filter. Keep
`on_delete=SET_NULL, null=True` on the model field if upstream redefines it.

---

## 20. AJAX navigation must not pile up listeners

**Files:** `resources/common.js` (`onWindowReady`, `registerPopper`, `register_time`,
`navigateTo`, `registerNavList`), `templates/course/grades_lesson.html`

Upstream's `navigateTo()` swaps page fragments and then calls `onWindowReady()` again, but
much of what `onWindowReady()` binds lives on `window`, `document`, `<html>` or `<body>`,
which navigation never replaces. Every AJAX navigation therefore added another copy: a
`visibilitychange` listener, a `.tabs` resize handler, an `<html>` click handler, a 10 s
ticker per `.time-with-rel` element (which also kept ticking on detached nodes), and two
Popper instances for the nav dropdowns, each with window `scroll` + `resize` listeners
that recompute on every scroll. `registerPopper`'s "already initialized" guard sits on the
trigger element, which navigation replaces, so it never fired. On the lesson-grades page the
`#js_media` block also re-ran featherlight 1.7.14, adding a document click handler whose
closure kept the previous grades table alive.

Measured on a copy of hncode.edu.vn (A03, #98): after 60 navigations with the CPU throttled
6x, a 40-step scroll on a lesson-grades page went from 52 ms to 8 s of long tasks. With the
patch every counter stays flat and scroll cost does not change with navigation count.

The patch binds those things once (or once per element), destroys the previous Popper and
keeps its listeners off while the menu is closed, makes `register_time` idempotent and
self-cleaning, toggles `window-hidden`/`window-visible` with `classList` instead of
overwriting `body.className`, and parses the navigation response twice instead of seven
times.

**Conflict risk:** medium. `common.js` changes upstream regularly. On conflict, keep
upstream's new behaviour and re-apply the rule the patch encodes: **anything
`onWindowReady()` binds to `window`, `document`, `<html>` or `<body>` must be bound once or
namespaced and rebound**. Re-check with the A03 harness numbers in PR #116 (listener counts
after 30 AJAX navigations must equal the counts after the first load).

---

## 21. A lesson can hide its problems' test data

**Files:** `judge/models/course.py` (`CourseLesson.hide_testcases`, migration `0276`),
`judge/utils/testcase_visibility.py`, `judge/views/submission.py` (`SubmissionStatus`),
`templates/submission/status-testcases.html`, `judge/views/course.py` (`CourseLessonForm`)

Upstream shows every non-contest submission's test input, expected output and checker
feedback to anyone who can open the submission. `CourseLesson.hide_testcases` hides them
for the lesson's problems **everywhere**: any submission of such a problem, whether it came
from the lesson, the problem page or a contest. A per-source rule would leave the problem
page as a side door, and submissions do not record a lesson anyway.

`SubmissionStatus.can_see_testcases()` is now split. `contest_allows_case_details()` is
upstream's old body, unchanged. `lesson_hides_testcases()` asks
`testcases_hidden_for()`. When a lesson hides the data, `can_see_own_output` keeps the
submitter's own output row. Test data is never computed for a viewer who may not see it.

Exempt from the lesson policy: superusers, problem editors, the submission's contest
editors and the Teacher/Assistant of a course with a hiding lesson.

**Conflict risk:** medium. Upstream changes `SubmissionStatus` and that template now and
then. On conflict, keep upstream's contest logic inside `contest_allows_case_details()`.
Keep the template rule as well: input, answer and judge feedback render only under
`can_see_testcases`, and the output row also renders under `can_see_own_output`.

---

## 22. Grades tables: pinned rank/student columns and a top scrollbar

**Files:** `resources/course.scss` (`.course-grades-page`), `templates/course/grades.html`,
`templates/course/grades_lesson.html`, `templates/course/grades-scroll-js.html`

Both grades tables pin the rank and student columns (`position: sticky`) while the score
columns scroll. A mirrored scrollbar sits above the table. Pinned cells use
`background: inherit` from the striped row, so they stay opaque and follow dark mode. The
separator lines use colours derived from `currentColor`, so `darkmode.css` does not have to
be regenerated. The student column overlaps the rank column by 1px to hide the
anti-aliased seam at fractional offsets.

The sync script assigns `onscroll` properties instead of adding listeners. It disconnects
its previous `ResizeObserver`s and namespaces its window handler. Re-running it on every
AJAX navigation therefore stacks nothing (see entry 20).

**Conflict risk:** low. On conflict keep upstream's table markup, then re-add the
`.grades-top-scroll` div before `.table-container` and the include in `js_media`.

---

## 23. Bulk deactivate / reactivate users; inactive sessions are dropped

**Files:** `judge/admin/profile.py` (`UserAdmin` actions), `judge/tasks/user.py`
(`revoke_user_sessions`), `judge/middleware.py` (`InactiveUserLogoutMiddleware`),
`judge/models/profile.py` (permission `judge.deactivate_user`, migration `0277`),
`templates/admin/auth/user/bulk_active_confirmation.html`

User deletion stays disabled (`has_delete_permission` is `False`; hard deletion is A24).
Instead, the user changelist offers two actions, *Deactivate* and *Reactivate selected
users*. Both are gated by `judge.deactivate_user`, so the checkbox column only appears for
accounts that hold it. Both go through a confirmation page and write one `LogEntry` per
account. Both skip superusers, staff and the acting account in either direction.

Sessions:

- **Django already refuses an inactive user's session.** `ModelBackend.get_user()` returns
  `None`, so `request.user` is anonymous. But the session row still names the user, and it
  would log them straight back in after reactivation.
- **The middleware now flushes a session whose `_auth_user_id` is inactive or gone.** Its
  old `user.is_authenticated and not user.is_active` branch could never fire for that
  reason. That is why `test_session_flushed_when_is_active_flips_false` had been failing.
- **Deactivation also queues `revoke_user_sessions`.** That task covers sessions that never
  come back while the account is inactive. It runs on celery because sessions are not
  indexed by user: it decodes every live session, about 227k on Green, which takes 40 s or so.

`CustomModelBackend.authenticate` does not check `is_active` itself. The login form
(`AuthenticationForm.confirm_login_allowed`) does, and a test pins that.

**Conflict risk:** low. Upstream rarely touches `UserAdmin` or this middleware.

---

## 24. Grades tables refresh themselves

**Files:** `judge/views/course.py` (`GradesLiveRefreshMixin` on `CourseStudentResults` and
`CourseStudentResultsLesson`), `judge/utils/grades_version.py`,
`templates/course/grades-live-js.html`, `templates/course/grades*.html`

Both grades pages poll their own URL every 30 s with `?live=1&since=<token>`.
`grades_version()` aggregates everything the table is computed from: students,
`BestSubmission`, `BestQuizAttempt`, course-contest participations, and the lesson,
problem, quiz and contest configuration. If the token is unchanged the view answers an
empty `204` before any grade is computed. Otherwise it renders the page as usual and the
script swaps in the new `<table>`.

The token is cached for 10 s per table (`cached_grades_version`). On the biggest course
the aggregate reads about 12k rows (0.2 s), and a whole class polling would otherwise pay
that for every poll. With the cache an idle poll costs about 10 ms.

The script sends one request at a time and drops stale answers. It sends nothing while
the tab is hidden and makes one catch-up poll when the tab returns. It swallows network
errors. On AJAX navigation it clears its previous timer and binds its visibility listener
once, following entry 20.

**Conflict risk:** low. On conflict keep upstream's grade computation. Then re-add the
mixin to both views, the `data-grades-version` attribute on `.table-container`, and the
include.

---

## 25. Strict contests lock instead of disqualifying; quizzes inside the exam

**Files:** `judge/utils/contest_strict.py` (`lock_participation`, `unlock_participation`,
`strict_problem_lock`, `strict_quiz_gate`), `judge/views/contest_strict.py`,
`judge/views/quiz.py`, `judge/views/contests.py`, `judge/views/problem.py`,
`judge/models/contest.py` (`ContestParticipation.strict_locked_at`, migration 0278),
`resources/contest-strict.js`, `resources/quiz.js`, `templates/contest/violations.html`,
`templates/contest/strict_consent.html`, `templates/contest/contest-problem-sidebar.html`

Builds on the strict mode of PR #76. Reaching `strict_violation_limit` no longer
disqualifies. It sets `strict_locked_at`, logs `auto_lock`, and notifies both the
contestant and the contest's authors and curators. Scores and rating are untouched.
While a participant is locked the server refuses submissions, the IDE, the problem page,
its PDF and raw views, and every quiz action (detail, start, take, save, upload, delete,
submit). A quiz attempt whose time or contest has run out can still be submitted, so
locking never loses an answer. Locked JSON endpoints answer 403 with `"locked": true`.

The "Unlock" button on `/contest/<key>/strict/violations` (served by `ContestStrictUnban`)
unlocks a locked participant.
`reset_strict_session()` clears the lock, the counter and the armed flag, logs
`admin_unlock` with the reason the administrator typed, and notifies the contestant. The
locked page polls the heartbeat every 15 s and reloads itself once unlocked. The
violations page refreshes every 15 s.

The default limit for a new strict contest is 1: the first exit locks. With a limit of 1
the grace period cannot help, because the exit itself is the counted violation. Set 2 to
give one warning first. Paste and cut are still blocked and logged, but they no longer
count towards the limit: with a limit of 1 a stray Ctrl+V would lock someone out.

Quizzes that belong to the contest are proctored too. Their URLs count as allowed
navigation (`quizCodes` in the strict config), the IDE sidebar lists them, and quiz
autosave keeps a localStorage queue (`quiz-pending:<save url>`) that retries every 10 s
and is restored on reload. An answer typed while offline or locked is never lost.

`contest-strict.js` does not run inside a frame. The IDE used to submit into a hidden
iframe whose page was the IDE again. The script running in that iframe reported every
submission as "window blurred", and with a limit of 1 the first submission locked the
contestant. A `blur` is also ignored when `document.hasFocus()` is still true, because
focus moved into one of our own frames. Since patch 30 the IDE submits with `fetch()`
and has no iframe, but the guard stays.

`compilemessages -l vi` **and `compilejsi18n -l vi`** must run on the box when this ships.
The JS strings reach the browser through `static/jsi18n/vi/djangojs.js`, which
`compilejsi18n` writes. It is not a collectstatic output.

**Conflict risk:** low. This is all in fork-only code. On conflict keep upstream, then
re-apply the gates. Check that every quiz view still calls `_strict_quiz_lock` (detail,
start) or `strict_quiz_gate` (take, save, upload, delete, submit).

---

## 26. Code blocks are light in light mode

**Files:** `resources/markdown.css` (the `--md-code-*` palette and the outline),
`resources/content-description.scss` (`.highlighttable`), `resources/darkmode-theme.css`

Upstream draws every code block in Monokai, even in light mode. That covers statement
fences, the submission source and anything else passed through `highlight_code()`. In
light mode the `--md-code-*` variables are now a GitHub-like palette: white background,
`#24292f` text, and every token at least 4.5:1 against white. The block has a 1px
`#d0d7de` outline. Samples were already light and are unchanged.

Dark mode keeps Monokai. `darkmode-theme.css` re-pins the original values on `:root`.
DarkReader's own rules read the `--darkreader-*` copies it converted, so the re-pin only
reaches rules DarkReader never snapshotted, which is exactly where the old values applied.
Screenshots on dev of a statement, a filename block, tabs and a submission are
pixel-identical to before in dark mode.

The outline is an inset `box-shadow`, not a border. A border, even a transparent one,
shifts the layout by 1px, and dark mode would no longer match the old pixels. A block
under a filename bar is outlined on three sides only.

**Conflict risk:** low. On conflict take upstream's `markdown.css`, then re-apply the
light variable block and the three `box-shadow` outlines.

---

## 27. Problem metadata row spans the full width

**Files:** `templates/problem/problem.html` (`problem-meta-row` class),
`resources/problem.scss`

The five blocks on the problem page are Points, Time limit, Memory limit, Input and
Output. Upstream lays them out in a 3+2 grid, but at 1100px and wider a `.d-flex-problem`
rule made the row a flex row, and the blocks kept their natural width with the leftover
space as gaps between them. The row is now a 30-column grid. Each block picks its span
from a container query on the row's own width:

- 5 equal blocks at 52rem and wider.
- 3 + 2 from 28rem.
- One per line below that.

A wrapped row never leaves a lone block, and a long file name wraps inside its block. The
raw/print page and the contest problemset don't carry the class, so they keep upstream's
layout. The `.d-flex-problem` rule was dead after this change and is removed.

**Conflict risk:** low. On conflict keep upstream's markup, then re-add the class and the
`.problem-meta-row` block with its two `@container` rules.

---

## 28. Action bar: Like only, the number is the like count

**Files:** `templates/actionbar/list.html`, `templates/actionbar/media-js.html`,
`judge/views/pagevote.py` (`vote_page`), `judge/models/pagevote.py`
(`PageVote.like_count`), `resources/actionbar.scss`

The action bar on problems, posts and contests no longer offers Dislike. `vote_page`
refuses `delta=-1` with a 400, so no new downvote can be stored. The number beside Like
is now the **like count** (`like_count()`), not the net `score` (likes − dislikes). It
reads the same cached voter map as `vote_score`, so a feed costs no extra query. The JSON
answer adds `like_count` and keeps `current_score`.

Existing downvotes are **kept**, as the owner decided. They still count in
`PageVote.score` and in authors' `contribution_points`. Someone with an old dislike sees
Like unpressed, and pressing it replaces the dislike. `VoteService.vote` still accepts
-1, so tests and the contribution tooling still work. Only the browser endpoint is
closed.

Comment voting (`judge/views/comment/`) is a separate system and keeps its up/down votes.

**Conflict risk:** low. On conflict keep upstream's markup and logic, then remove the
dislike span and `pagevote_downvote`, re-add the `delta == -1` refusal, and point the
counter at `like_count()`.

---

## 29. Per-user code background presets

**Files:** `judge/models/choices.py` (`CODE_THEMES`, `CODE_THEME_ACE`),
`judge/models/profile.py` (`Profile.code_theme`, `editor_ace_theme`), migration
`0279_profile_code_theme`, `judge/forms.py` (`ProfileForm`),
`templates/user/edit-profile.html`, `templates/base.html` (`<html data-code-theme>`),
`resources/markdown.css` (the preset blocks), and the Ace call sites that now read
`editor_ace_theme` (`judge/views/problem.py`, `judge/forms.py`, `judge/admin/{submission,
runtime,contest}.py`, `templates/problem/solution_codes.html`).

Settings has a **Code background** choice with four values: Default, which follows
light/dark exactly as patch 26 left it, plus White, Light gray and Dark. It is stored per
user on `Profile`, so it follows the account across devices and survives re-login. It is
saved through the existing edit-profile form, which already provides auth, CSRF and
choices validation. There are presets only, and no free colour. Each preset is a complete
`--md-code-*` palette with every token at least 4.5:1 against its background. Dark is
Monokai with brighter comment (`#a59f85`) and operator/special (`#ff6188`) colours,
because the stock ones are 2.7:1 and 3.5:1. The site's default dark mode keeps stock
Monokai.

`base.html` emits `data-code-theme` only when a preset is set, so for everyone on Default
the page is byte-identical. `:root[data-code-theme=…]` outranks both the `:where(:root)`
palette and `darkmode-theme.css`'s `:root` re-pin. It also re-points DarkReader's converted
`--darkreader-*--md-code-*` copies at the preset, because otherwise dark mode would ignore
the preset.

The editor follows too. A preset pins Ace to `github` (White, Light gray) or `monokai`
(Dark) and gives it the preset's background, so the editor, statement code and submission
source match. With no preset, the user's own **Editor theme** applies as before.

**Conflict risk:** low. On conflict keep upstream's side, then re-add the field and its
migration, the `ProfileForm` field, the `<html>` attribute, the preset CSS block and the
`editor_ace_theme` reads.

---

## 30. Online IDE, "Run" with your own input, and submitting without leaving the page

**Files:** `judge/models/code_run.py` (`CodeRun`), migration `0280_coderun`,
`judge/utils/code_run.py`, `judge/judgeapi.py` (`judge_run`, `abort_run`),
`judge/bridge/run_handler.py` (new) and `judge/bridge/judge_handler.py` (`can_judge`,
`submit`, `on_packet`), `judge/views/ide.py` (new: `ProblemIDE`, `problem_run`,
`code_run_status`, `code_run_abort`, `submission_json`), `judge/views/problem.py`
(`is_async_submit`, the JSON branches of `problem_submit`, `ProblemDetail.get_draft_scope`,
`submit_form_async`), `judge/views/contests.py` (`ContestIDE`, see "Strict contest IDE"
below), `resources/contest-strict.js`, `dmoj/urls.py`,
`templates/problem/{ide,submit-tracker-js}.html` (new), `templates/problem/{problem,
submit-form,submit-form-media-js}.html`, `resources/{ide.js,ide.css,submit-tracker.js}`
(new), `resources/problem.scss`, `resources/darkmode-theme.css`. Issues #110 (A20), #114
(A22), #137 (A26).

**Run (A22).** The judges speak only "grade submission S against problem P", where P is a
directory under the shared problem root. A run reuses that protocol unchanged: the web
process writes a throwaway problem, `__run_<id>_<hmac>/` with one `N.in`/`N.out` pair per
test case the user typed, and sends a normal `submission-request` with **submission id
`-run.id`**. The bridge routes every packet with a negative id to `RunHandlerMixin` instead
of the Submission handlers, and removes the directory when the run ends. Consequences:

- Nothing executes in the web or bridge processes, and the judge image is unchanged.
- A run is never a `Submission`: no points, rankings, `BestSubmission` or contest score, and it
  never reads the problem's test data (only its limits and file I/O names). Limits are the
  problem's (or `LanguageLimit`'s), capped by `DMOJ_RUN_MAX_TIME_LIMIT` / `_MAX_MEMORY_LIMIT`.
- Runs share the judges' queue at priority 2 and the bridge's one-judging-per-user cap.
- One active run per user, `DMOJ_RUN_PER_MINUTE` (10) per minute, up to `DMOJ_RUN_MAX_CASES`
  (6) cases and `DMOJ_RUN_MAX_INPUT_LENGTH` characters; `DMOJ_RUN_ENABLED = False` turns it off.
  Owner-only status/abort: anyone else's run id is a 404.
- In a live strict contest a run needs the same live proctored session as a submission.

**Traps.** The directory must sit *directly* in the problem root: the judge resolves an id as
`<root>/<id>`, and it also builds temp file names from the id, so a nested `__runs__/x` id dies
in `create_files` with `FileNotFoundError`. (Its `storage_namespace` support would avoid that,
but this fork only builds the problem-root cache for the default namespace.) Each judge also
watches the root with watchdog and **rescans on every file event**, debounced to one rescan per
~3.5 s -- about 0.5 s of judge CPU for Green's 20k problems, plus a 245 KB problem list to the
bridge. So a run costs each judge one rescan. Writing elsewhere and renaming the directory in
does not help: watchdog emits file-created events for the contents of a moved-in directory. To
keep it at one, the bridge does **not** delete a finished run's directory; each new run sweeps
directories older than 30 minutes (longer than any queue wait), so deletions fall into the creation's debounce window. Rows
older than `DMOJ_RUN_KEEP_DAYS` (3) are swept on every 25th run.

**Async submit (A26).** The problem page and the IDE post the existing form with `fetch()` and
`X-Requested-With: XMLHttpRequest`; `problem_submit` then answers every outcome as JSON (201
with the submission, or 400/403/429 with a message) instead of a redirect or an HTML error page.
**`problem_submit` is still the only place submissions are created**, and every check (CSRF,
login, access, queue limit, contest limits, rate limit, strict gate) runs unchanged before any
JSON branch. A plain form post behaves exactly as before; the standalone submit page still
uses it.
`submit-tracker.js` adds a result card under the form, polls `/submission/<id>/json` (same
`is_accessible_by` check as the submission page; a hidden result is never sent) and shows one
bottom-right toast per submission when grading ends. It never resends on a network error.

**IDE page.** `/problem/<code>/ide` is `ProblemDetail` with another template, so access and the
strict redirect are inherited: a strict contestant is sent to the proctored contest IDE, never
here. Statement | editor over a console (test cases, run result, submission), resizable,
Ctrl+' to run, Ctrl+Enter to submit. Test cases start from the statement's examples (best effort,
editable) and are kept per problem in `localStorage`.

**Strict contest IDE.** `ContestIDE` is the same page in contest mode (`IDEContextMixin`,
`is_contest_ide`), replacing the old `contest/ide.html`. A navigation drops fullscreen, so
nothing in it navigates:

- The contest's problems are chips in the header (a `div`, not `<nav>`: base.scss styles every
  `nav` as the site navbar). `contest-strict.js` intercepts a chip click and calls
  `window.HNIDE.switchTo(href)` in `ide.js`, which fetches the problem's IDE page, parses it
  with `DOMParser` (its scripts never run) and swaps in the statement, chips, form action,
  language list and `#hn-ide`'s `data-config` (per-problem run URL, file I/O, recent
  submissions, draft scope). The editor saves the old problem's draft and loads the new one's.
- The URL follows with `replaceState`, **not** `pushState`: in Chromium, Back fires
  `beforeunload` even inside the document, which raises the strict leave prompt, and that
  prompt drops fullscreen. Back no longer walks through problems; the chips do.
- Submitting is the async `fetch()` above; the hidden iframe is gone. `contest-strict.js`
  no longer marks a `data-async` form's submit as a navigation, since that would blind
  monitoring for 8 s.
- Run is available. `problem_run` requires the same live proctored session as submitting.
- "Load code from a file" is not shown in contest mode, because it would be pasting under another
  name. The IDE's own fullscreen button is not shown either, because a nested fullscreen
  would confuse exit detection.
- "My submissions" lists only this contest's submissions.

**Drafts (A20).** The editor autosaves under `draft:<profile>:<contest or ->:<problem>:<language>`
on the problem page and the IDE. The old `submit:<language>` key loaded one problem's code into
every other problem; such keys are **deleted, not migrated**, because they cannot be attributed
to a problem.

**Deploy:** migrate (`0280`), `compilemessages -l vi`, `make_style.sh` + collectstatic, restart
**all four** services (the bridge carries half of this).

**Conflict risk:** medium in `judge_handler.py` (three small hooks: `can_judge`, `submit`,
`on_packet`) and `problem_submit` (JSON early-returns beside each existing error return). Keep
upstream's side and re-add the hooks; the rest is in new files.

---

## 31. Existing-profile proxies must not evaluate creation defaults

**Files:** `judge/models/profile.py`, avatar/user-link/select2/chat and contribution helpers.

`Profile.language` resolves its default from the current database when a profile is created,
so deleting/replacing a language or rolling back a transaction cannot leave a cached FK.
Read-only proxies for existing IDs must use `Profile.get_cached_instance(id)` (or its batched
counterpart), which defers that FK. Calling `Profile(id=id)` for an avatar/link evaluates
the creation default and adds a query per call. Do not use these proxies to create/save
profiles. Accessing a deferred language loads the existing user's preference, not the default.

## 32. Grades versions and spreadsheet snapshots

**Files:** `judge/utils/grades_version.py`, `judge/views/course.py`, `judge/views/contests.py`.

The version includes row identities and values: swapping two scores must change the token
even when their sum is unchanged. MariaDB/MySQL reduces large best/quiz/participation sets
to aggregate row checksums instead of transferring every grade to Python. Hidden-best
membership and the visible-submission fallback are included. Other DB engines stream rows
with bounded Python memory. This is a UI change token, not an authentication primitive.

Pollers use the shared cache directly, bypassing request-local L0. A ten-second lease avoids
duplicate cold computations while valid; fresh tokens last ten seconds and the last token
is retained briefly during refresh. Cold contenders get a temporary token and refresh once
the owner finishes. A cache outage uses a rotating token, so pages remain usable and do not
permanently stop refreshing. Very slow computations exceeding the lease, DB work on the
largest real courses and full-page rendering still need staging load validation.

Course/Lesson XLSX percentages store ratios with a percentage number format. Contest final
HTML/CSV/XLSX must use both `score_final` and `format_data_final`; never mix final totals with
frozen per-problem cells. Keep final access checks and hidden-result masking. The compact
toolbar offers XLSX to contest editors; the existing CSV HTTP format keeps its scoreboard
access rules. Search/friend/favorite filters retain ranks from the selected live/virtual
cohort, rather than restarting at rank one.

## 33. IDE and problem-page UI contracts

**Files:** `resources/ide.js`, `resources/contest-strict.js`, problem templates and styles.

- The IDE is also available in non-strict contests; strict contests still enforce the
  proctored-session gate. This deliberately expands the old strict-only IDE route.
- Submit uses Any judge by default, including for editors; the selector is hidden while
  server validation remains for existing callers.
- The IDE form carries `ide_profile`, the account it was rendered for. Run and Submit use
  the current CSRF cookie, so signing in again in another tab does not break an open IDE;
  the server answers 409 when `ide_profile` is not the signed-in account. The in-place
  switch and the problem-status refresh ignore pages rendered for another account. Never
  use the renewed token without sending `ide_profile`.
- The submit forms on the problem page and the separate submit page carry the same
  `ide_profile` field and also renew their token when submitting, including before a
  direct upload asks for its address. That request names the account too, so a mismatch is
  refused before the upload. The separate page gets the refusal as a normal page
  (`submit-refused.html`) that says where the draft is and links back to the problem, in the
  contest the form was rendered in (`submit_contest`).
- In-place switches invalidate pending Run creation/polls. Only the latest problem switch
  may update the page or URL. Custom cases and I/O preferences include the user's draft
  scope; old unscoped keys are not imported on shared computers.
- The Strict event and heartbeat requests carry the same account as `profile` (from the
  strict config). For another account the server records nothing and answers
  `other_account`; the page stays armed and keeps beating. The submit gate still needs a
  recent fullscreen beat from the participant's own account. A request without `profile`
  is handled as before.
- Keep the original menu. The compact left rail, logo alignment and dark page/editor styles
  are global to both deployed sites using this branch; QA both sites before deployment.
- Ordinal styles belong to the shared table stylesheet, including contest problem tables.
  Rebuild styles and bump asset tokens when changing compiled CSS or IDE/strict scripts.

## 34. Phone layouts and touch navigation

- The Lesson/Contest problem rail explicitly uses a block layout rather than
  inheriting the generic mobile flex sidebar. Below 800px it sits above the
  full-width statement; collapsing it produces a horizontally scrollable row
  of numbered status chips. Desktop keeps its expanded/collapsed left column.
- Navbar submenus have independent, labelled mobile buttons with
  `aria-expanded`/`aria-controls`. Parent links still navigate. Escape and
  outside clicks close the drawer and reset its state; AJAX rebinding replaces
  handlers. Desktop hover menus retain their behavior. At 800–1199px the v3
  navbar uses icons with accessible labels and titles to keep account controls
  on screen; the full desktop labels return at 1200px.
  Submenu buttons use a 44px minimum height to survive the legacy auto-height
  rule, plus explicit light/dark colors. Their computed hit areas and colors
  must be checked in both modes when navbar styles change.
- Problem-list columns are hidden by semantic classes rather than positional
  selectors, so signed-in/out tables behave consistently. Excess width scrolls
  inside the table wrapper instead of widening the whole page.
- Phone IDE actions and problem chips use separate toolbar rows. Language
  selection can shrink, draft status gets its own row, and obsolete Font Awesome
  icon names are replaced. This changes presentation, not Run/submission gates.
- Mobile forms use 16px text without restricting page zoom. Export and rail
  buttons have larger touch targets; problem action bars can wrap on tablets.
- Rebuild `style.css`/`course.css` for each site's existing Sass theme, then run
  `collectstatic`. Changed stylesheet/script links use `20261114mobile2`.
  No migration, dependency, scoring or permission changes. Actual iPhone Safari
  keyboard, pinch zoom and touch scrolling remain device acceptance checks.

## 34a. Exam library: menu styles, mock exam tabs, marks in place

**Files:** `judge/views/exam_library.py`, `judge/admin/exam_library.py`,
`judge/utils/exam_library.py`, `templates/exam_library/`, `templates/contest/list.html`
(`contest_list_tabs` block), `mock-list.html`, `resources/exam-library.css`,
`resources/exam-library-marks.js`, `locale/vi/LC_MESSAGES/django.po`

- `base.scss` makes every `<nav>` sticky above the page. `.exam-library nav` switches that
  off for the whole library, so a new `<nav>` there needs nothing more.
- Mock contests are created already over (`mock_configuration_error` insists on it). The
  mock list therefore has no Ongoing / Upcoming / Past tabs; old `?tab=` links show all.
- A mock exam closes when its source lesson or contest changes. The paper admin marks it
  "Cần đồng bộ" and can filter by it.
- Papers of a divided exam that match no division are listed under the division cards.
- Under a year heading of a division, `short_paper_title` drops the exam, year and division
  from the title. The paper page, search results and mock list keep the full title.
  A section of several divisions keeps their names, and a title whose year does not stand
  on its own, such as "(2024)", is kept whole.
- Up to 600px the division, tab and filter rows are one line each; the first two scroll
  sideways and `exam-library-filters.js` brings the current item into view.

**Conflict risk:** low; `templates/contest/list.html` only gains a block around the tabs.

## 35. Course list: exam tag bar and the admins' arranged order

**Files:** `judge/models/course.py` (`CourseTag.is_listed`, `Course.featured_order`,
`CourseTagOrder`, permission `order_courses`), migration `0306_course_order`,
`judge/utils/course_order.py`, `judge/views/course.py` (`CourseList`, `CourseOrderSave`),
`judge/admin/course.py`, `dmoj/urls.py` (`course_list_order`), `templates/course/list.html`,
`tag_bar.html`, `search-form.html`, `list_left_sidebar.html`, `resources/course-list.js`,
`resources/course.scss`, `locale/vi/LC_MESSAGES/django.po`

Changes what patches 11 and 12 built:
- `CourseList.get_queryset` filters by every `?tag=` and orders the Featured / All /
  Join tabs by `featured_order` (0 = unnumbered, last, by name), or by the chosen
  exam's `CourseTagOrder` rows. My Courses uses each member's own order. Upstream ordered by
  `-id`; do not put it back for those three tabs.
- Cards no longer show `about` or tags. The bar shows only exam chips; other chosen
  tags (divisions, old `region-` links) appear as removable filter chips under it.
  Featured with nothing chosen rotates through the exams every 5 s
  (`FEATURED_AUTOPLAY_MS`, swaps `[data-course-results]` in place).
- A student's card links to `course_continue`, which redirects to the lesson chosen by
  `pick_resume_lesson()` (`judge/utils/course_resume.py`); the course page shows the same lesson.
  `CourseMiddleware` stores it in `CourseVisit.last_lesson`: a view that opens a lesson, or
  something in it, sets `request.course_lesson_id`. The page of a sectioned Quiz is outside
  `/course/` and records the visit itself (`quiz_paper.intro`).
- A quiz the student can no longer take (attempts used, or closed) counts as done for that
  choice only: `settled_lesson_quizzes()` in `judge/utils/quiz_rules.py`. It ignores the
  score, so the button does not give away a hidden result. Keep passing `viewer` to
  `bulk_calculate_lessons_progress` in `get_student_lessons_progress`.
- Arrange mode (`?sort=1`, superuser or `judge.order_courses`, not `change_course`)
  lists up to `MAX_SORTED_COURSES` (500) on one page and warns when more exist.
  Saving renumbers in steps of 10; under a division filter `merge_order` only swaps the
  courses on screen.
- My Courses has its own Arrange mode for every member, and a hide button. Both are stored on
  the enrolment (`CourseRole.is_hidden_in_list`, `list_position`, migration `0313`) by
  `judge/utils/course_my_list.py` and only change `?tab=my`; access, grades and other lists
  never read them. Leaving a course deletes them, so joining again shows it. Courses joined
  since the last save come first. Code that changes a role saves only `role`, so it cannot
  put back an older arrangement.
- Arrange mode has up and down buttons on each card, because touch screens cannot drag.
- Hiding is separate from the bookmark: students bookmark courses they are studying, and those
  must not disappear.
- Small cards are a cookie (`course_list_compact`), not `localStorage`: the server needs it to
  put 24 instead of 9 courses on a page. A page past the end shows the last page.
- The Search box is beside the list from 800px up and below it on narrower screens, so My
  Courses has two Arrange links and shows one: an icon there, or a button above the list.
- The group course list skips `CourseList.get()`, so none of these three apply there.

**Traps:**
- `CourseTagOrder` is a plain model, not a `through` for `Course.tags`: admin
  `autocomplete_fields` refuses a custom `through`.
- The chip row is a `<div role="navigation">`, not `<nav>`: the site's `nav ul li`
  rules clip and uppercase the chips.
- `course.css` is outside the DarkReader snapshot (`darkmode-theme.css`), so the
  chips carry their own `[data-appearance="dark"]` colours. `$chip-colors` in
  `course.scss` must have `CHIP_COLORS` entries.

**Conflict risk:** medium in `judge/views/course.py` (`CourseList`) and `course.scss`.

## 36. Lesson order and the lesson editor

**Files:** `judge/utils/course_prerequisites.py` (`reorder_lessons`), `judge/signals/course.py`,
`judge/views/course.py` (`EditCourseLessonsView`, `EditCourseLessonsViewNewWindow`),
`templates/course/edit_lesson.html`, `edit_lesson_new_window.html`,
`resources/widgets/sortable_formset.js`

- `CourseLessonPrerequisite` refers to lessons by `order`. Upstream renumbers lessons without
  touching it, so a prerequisite jumps to whichever lesson takes the number. Renumber only
  through `reorder_lessons()`: it moves prerequisites with their lessons in one transaction,
  drops ones that point at deleted lessons, and refuses an order that puts a lesson before one
  it requires. Deleting a lesson deletes its prerequisites (`judge/signals/course.py`), since a
  new lesson can take its order. The lesson editor ignores its hidden `order` field, because
  the lessons may have been rearranged since the page was opened.
- The Prerequisites tab adds rows by lesson ID (`add_prereqs`) and sends only the new ones.
  The JSON editor still works with orders and replaces everything, so it also posts the lesson
  orders and prerequisites its page was showing, and `replace_prerequisites()` refuses the save
  if either has changed. Upstream posts the whole table by order, then deletes and recreates it
  outside a transaction. Every action that changes prerequisites takes the course lock first.
  Upstream's unused `add_prereq` action is removed.
- `CourseDetail` clears `needs_progress_recalculation` before computing the unlock states, and
  sets it again if that fails. Upstream clears it afterwards, losing a change made meanwhile.
- The lesson editor validates the lesson, its problems and its quizzes before writing any of
  them. Upstream saved the lesson, skipped an invalid problem or quiz formset and redirected
  as if all was saved. An invalid page now comes back with the typed values and the errors.

**Conflict risk:** medium in `judge/views/course.py`.

## Not patches (recorded so they are not "fixed" again)

- **Admin add-form 403s** on `submission`, `auth/user`, `profile` and `admin/logentry` are **by
  design** — `has_add_permission` returns False (e.g. `judge/admin/submission.py`).
- **No API v1 tests in `test_hidden_results.py`.** Upstream `e23da395` removed every `/api/`
  route from `dmoj/urls.py`, but upstream's `test_contest_api_masks_hidden_problem_breakdown` and
  `test_user_submission_api_masks_public_hidden_result` still request `/api/contest/info/` and
  `/api/user/submissions/`, so they 404. We deleted them (#132). If a sync brings them back,
  delete them again, unless the routes have come back too. `judge/views/api/api_v1.py` is
  left in place as dead code to keep the diff small.
- **`score=0` on a contest participation is usually correct.** 504 of the 507 such rows are
  *virtual* participations, and every contest format clamps scoring to
  `sub.date < contest.end_time`; a virtual run happens after the contest ends, so nothing
  scores. Blue (the previous production) shows the same zeros. Check `virtual` first and diff
  against the old production before "fixing" historical contests.
- **`BestSubmission` / `BestQuizAttempt` are upstream-only tables** with no counterpart in the
  fork, so no data migration can populate them. They must be **rebuilt from `judge_submission`
  after any data load**, or every course grade and problem-completion state reads 0. This is
  data, not code — it is recorded here because the symptom looks exactly like a code bug.

  **Rebuild for every judged `(user, problem)` pair — never for a filtered subset.** The rows
  are only ever written by `finished_submission()` at judge time, so *migrated* submissions
  never produce one. A scope-limited backfill therefore leaves a permanent hole: any pair that
  becomes relevant **later** — a lesson created, a problem added to a lesson, a student
  enrolled — has no row and silently reads 0, because the submissions it would be built from
  were judged long before and will never be re-judged.

  This is not hypothetical. The July 2026 migration backfilled only
  `problem_id IN (courselessonproblem) AND user_id IN (courserole)` *as of that date*. A week
  later **26,438 pairs had no row at all** — 920 of them inside course lessons, where students
  with a perfect AC were shown 0. The rest silently broke the solved/attempted markers on the
  problem list, since `user_completed_ids` reads the same table.

  Verify with the query below; it must return 0. A `JOIN` against `judge_bestsubmission` is
  **not** a valid check — a missing row cannot appear on either side of an inner join, so a
  join-based query reports "all clean" precisely when rows are absent. Use a `LEFT JOIN … IS
  NULL`:

  ```sql
  SELECT COUNT(*) FROM (
    SELECT DISTINCT s.user_id, s.problem_id
    FROM judge_submission s
    LEFT JOIN judge_bestsubmission b
      ON b.user_id = s.user_id AND b.problem_id = s.problem_id
    WHERE s.status = 'D' AND s.case_total > 0 AND b.id IS NULL
  ) t;
  ```

  Repair by calling `BestSubmission.recalculate_for_user_problem(user_id, problem_id)` for each
  missing pair rather than writing SQL — it is the same code path the judge uses, so the result
  cannot drift from it, and `BestSubmission.save()` refreshes the affected lesson grades on the
  way through. Budget roughly 20 minutes per 25k pairs. Creating a missing row can only raise a
  grade or turn an icon green, never the reverse, so the operation is safe to run on a live site;
  follow it by dirtying `user_completed_ids` / `user_attempted_ids` for the affected profiles.

## Operational rule

`green-bridged` and `green-celery` are long-lived Python processes that load code once at
start. **After any deploy, restart all three services, not just the site:**

```
supervisorctl restart green-site green-bridged green-celery
```

Restarting uwsgi alone silently leaves the bridge and worker on stale code, and the failure
then surfaces far from its cause. In July 2026 a stale `green-bridged` ran pre-patch code for
two days: every contest score stayed 0 while the web process behaved perfectly.

**Never change `judge_problem.points` with direct SQL.** It bypasses every ORM hook — no admin
log, no reversion record, no rescore of the already-judged submissions, no `BestSubmission`
rebuild. A bulk `100 -> 1` re-pointing done this way is what surfaced patch 9, and it left
`Submission.points` stale on 632 problems (which still feeds contest scoring, performance points
and the problem-list score column). Re-point through the admin or a `manage.py` command, and
follow it with a rejudge.
