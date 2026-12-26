from django.db.models import F, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.encoding import smart_str
from django.utils import timezone
from django.views.generic.list import BaseListView

from chat_box.utils import encrypt_url

from judge.jinja2.gravatar import gravatar
from judge.models import (
    Contest,
    Organization,
    Problem,
    Profile,
    Quiz,
    QuizQuestion,
    CourseLesson,
)


def _get_user_queryset(term, org_id=None):
    if org_id:
        try:
            qs = Organization.objects.get(id=org_id).members.all()
        except Exception:
            raise Http404()
    else:
        qs = Profile.objects
    if term.endswith(" "):
        qs = qs.filter(user__username=term.strip())
    else:
        qs = qs.filter(user__username__icontains=term)
    return qs


class Select2View(BaseListView):
    paginate_by = 20

    def get(self, request, *args, **kwargs):
        self.request = request
        self.term = kwargs.get("term", request.GET.get("term", ""))
        self.object_list = self.get_queryset()
        context = self.get_context_data()

        return JsonResponse(
            {
                "results": [
                    {
                        "text": smart_str(self.get_name(obj)),
                        "id": obj.pk,
                    }
                    for obj in context["object_list"]
                ],
                "more": context["page_obj"].has_next(),
            }
        )

    def get_name(self, obj):
        return str(obj)


class UserSelect2View(Select2View):
    def get(self, request, *args, **kwargs):
        self.org_id = kwargs.get("org_id", request.GET.get("org_id", ""))
        if self.org_id:
            # Same rule as the group's Members page: open groups, or members
            # and admins -- and never a group the viewer cannot see (A05).
            org = Organization.objects.filter(id=self.org_id).first()
            profile = request.profile
            allowed = (
                org is not None
                and org.is_visible_to(profile)
                and (
                    org.is_open
                    or request.user.is_superuser
                    or (
                        profile is not None
                        and (org.is_member(profile) or org.is_admin(profile))
                    )
                )
            )
            if not allowed:
                raise Http404()
        return super(UserSelect2View, self).get(request, *args, **kwargs)

    def get_queryset(self):
        return (
            _get_user_queryset(self.term, self.org_id)
            .annotate(username=F("user__username"))
            .only("id")
        )

    def get_name(self, obj):
        return obj.username


class OrganizationSelect2View(Select2View):
    def get_queryset(self):
        queryset = Organization.objects.filter(name__icontains=self.term)

        # If user is superuser, show all organizations
        # if self.request.user.is_superuser:
        #     return queryset

        # For regular users, only show organizations they are admin of
        if self.request.user.is_authenticated:
            profile = self.request.user.profile
            # Show only organizations where user is an admin
            admin_org_ids = profile.get_admin_organization_ids()
            queryset = queryset.filter(id__in=admin_org_ids)
        else:
            # Anonymous users should see no organizations
            queryset = queryset.none()

        return queryset


class ProblemSelect2View(Select2View):
    def get_queryset(self):
        return (
            Problem.get_visible_problems(self.request.user)
            .filter(Q(code__icontains=self.term) | Q(name__icontains=self.term))
            .distinct()
        )


class ContestSelect2View(Select2View):
    def get(self, request, *args, **kwargs):
        self.problem_id = kwargs.get("problem_id", request.GET.get("problem_id", ""))
        return super(ContestSelect2View, self).get(request, *args, **kwargs)

    def get_queryset(self):
        if self.request.GET.get("editable") == "1":
            from judge.utils.quiz_workspace import editable_contests

            q = editable_contests(self.request.user)
        else:
            q = Contest.get_visible_contests(self.request.user)
        q = q.filter(Q(key__icontains=self.term) | Q(name__icontains=self.term))
        if self.request.GET.get("upcoming") == "1":
            q = q.filter(start_time__gt=timezone.now())
        if self.problem_id:
            q = q.filter(problems=self.problem_id)
        return q.order_by("start_time", "pk")


class UserSearchSelect2View(BaseListView):
    paginate_by = 20

    def get_queryset(self):
        return _get_user_queryset(self.term)

    def get_json_result_from_object(self, pk):
        profile = Profile.get_cached_instance(pk)
        return {
            "text": profile.username,
            "id": pk,
            "gravatar_url": gravatar(
                pk,
                self.gravatar_size,
            ),
            "display_rank": profile.get_display_rank(),
        }

    def get(self, request, *args, **kwargs):
        self.request = request
        self.kwargs = kwargs
        self.term = kwargs.get("term", request.GET.get("term", ""))
        self.gravatar_size = request.GET.get("gravatar_size", 32)

        self.object_list = self.get_queryset().values_list("pk", flat=True)

        context = self.get_context_data()

        return JsonResponse(
            {
                "results": [
                    self.get_json_result_from_object(pk)
                    for pk in context["object_list"]
                ],
                "more": context["page_obj"].has_next(),
            }
        )

    def get_name(self, obj):
        return str(obj)


class ContestUserSearchSelect2View(UserSearchSelect2View):
    def get_queryset(self):
        contest = get_object_or_404(Contest, key=self.kwargs["contest"])
        if not contest.is_accessible_by(
            self.request.user
        ) or not contest.can_see_full_scoreboard(self.request.user):
            raise Http404()

        return Profile.objects.filter(
            contest_history__contest=contest, user__username__icontains=self.term
        ).distinct()


class TicketUserSelect2View(UserSearchSelect2View):
    def get_queryset(self):
        return Profile.objects.filter(
            tickets__isnull=False, user__username__icontains=self.term
        ).distinct()

    def get_json_result_from_object(self, pk):
        profile = Profile.objects.select_related("user").get(id=pk)
        return {
            "text": profile.username,
            "id": profile.username,  # Use username as ID instead of pk for filtering
            "gravatar_url": gravatar(
                pk,
                self.gravatar_size,
            ),
            "display_rank": profile.get_display_rank(),
        }


class AssigneeSelect2View(UserSearchSelect2View):
    def get_queryset(self):
        return Profile.objects.filter(
            assigned_tickets__isnull=False, user__username__icontains=self.term
        ).distinct()

    def get_json_result_from_object(self, pk):
        profile = Profile.objects.select_related("user").get(id=pk)
        return {
            "text": profile.username,
            "id": profile.username,  # Use username as ID instead of pk for filtering
            "gravatar_url": gravatar(
                pk,
                self.gravatar_size,
            ),
            "display_rank": profile.get_display_rank(),
        }


class ChatUserSearchSelect2View(UserSearchSelect2View):
    def get_json_result_from_object(self, pk):
        if not self.request.user.is_authenticated:
            raise Http404()
        profile = Profile.get_cached_instance(pk)
        return {
            "text": profile.username,
            "id": encrypt_url(self.request.profile.id, pk),
            "gravatar_url": gravatar(
                pk,
                self.gravatar_size,
            ),
            "display_rank": profile.get_display_rank(),
        }


class ProblemAuthorSearchSelect2View(UserSearchSelect2View):
    def get_queryset(self):
        return Profile.objects.filter(
            authored_problems__isnull=False, user__username__icontains=self.term
        ).distinct()

    def get_json_result_from_object(self, pk):
        return {
            "text": Profile.get_cached_instance(pk).username,
            "id": pk,
        }


class QuizUserSearchSelect2View(UserSearchSelect2View):
    def get_queryset(self):
        quiz = get_object_or_404(Quiz, code=self.kwargs["quiz"])
        # Check if user can edit this quiz
        if not quiz.is_editable_by(self.request.user):
            raise Http404()

        return Profile.objects.filter(
            quiz_attempts__quiz=quiz, user__username__icontains=self.term
        ).distinct()


class QuizSelect2View(Select2View):
    def get_queryset(self):
        queryset = Quiz.objects.filter(
            Q(code__icontains=self.term) | Q(title__icontains=self.term)
        )

        # Filter by permissions if user is not superuser
        if self.request.user.is_authenticated and not self.request.user.is_superuser:
            profile = self.request.user.profile
            queryset = queryset.filter(
                Q(is_public=True)
                | Q(authors__id=profile.id)
                | Q(curators__id=profile.id)
            ).distinct()
        elif not self.request.user.is_authenticated:
            queryset = queryset.none()

        return queryset

    def get_name(self, obj):
        return f"{obj.code} - {obj.title}"


class QuizQuestionSelect2View(Select2View):
    def get_queryset(self):
        queryset = QuizQuestion.objects.filter(
            Q(title__icontains=self.term) | Q(content__icontains=self.term)
        )

        # Filter by permissions if user is not superuser
        if self.request.user.is_authenticated:
            if not self.request.user.is_superuser:
                profile = self.request.user.profile
                # Show public questions or questions user can edit
                queryset = queryset.filter(
                    Q(is_public=True)
                    | Q(authors__id=profile.id)
                    | Q(curators__id=profile.id)
                ).distinct()
        else:
            # Anonymous users only see public questions
            queryset = queryset.filter(is_public=True)

        return queryset

    def get(self, request, *args, **kwargs):
        self.request = request
        self.term = kwargs.get("term", request.GET.get("term", ""))
        self.object_list = self.get_queryset()
        context = self.get_context_data()

        return JsonResponse(
            {
                "results": [
                    {
                        "text": smart_str(self.get_name(obj)),
                        "id": obj.pk,
                        "type": obj.get_question_type_display(),
                    }
                    for obj in context["object_list"]
                ],
                "more": context["page_obj"].has_next(),
            }
        )

    def get_name(self, obj):
        return f"Q{obj.pk}: {obj.title}"


class CourseLessonSelect2View(Select2View):
    def get_queryset(self):
        queryset = CourseLesson.objects.filter(
            Q(title__icontains=self.term)
            | Q(course__name__icontains=self.term)
            | Q(course__slug__icontains=self.term)
        )
        if self.request.GET.get("visible") == "1":
            queryset = queryset.filter(is_visible=True)

        # Lessons of courses the user can edit (A05). This feeds the admin
        # quiz-to-lesson picker. The old filter also listed lessons of every
        # public course, and its `course_roles__user` lookup does not exist on
        # Course (that related name is on Profile), so it raised FieldError.
        if self.request.user.is_authenticated and not self.request.user.is_superuser:
            from judge.models.course import EDITABLE_ROLES

            profile = self.request.user.profile
            queryset = queryset.filter(
                course__courserole__user=profile,
                course__courserole__role__in=EDITABLE_ROLES,
            ).distinct()
        elif not self.request.user.is_authenticated:
            queryset = queryset.none()

        return queryset.select_related("course").order_by("course__name", "order", "pk")

    def get_name(self, obj):
        return f"{obj.course.name} - {obj.title}"
