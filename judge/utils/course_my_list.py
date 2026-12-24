"""Each member's own My Courses list: which courses are hidden, and their order.

Both are kept on the enrolment (`CourseRole`) and only that member sees them.
Rows are written with queryset updates: the role itself does not change, so the
cached member lists need no invalidation.
"""

from django.db import transaction
from django.db.models import F, OuterRef, Subquery

from judge.models.course import CourseRole
from judge.utils.course_order import merge_order


def filter_my_courses(queryset, profile, hidden=False):
    """Only the courses `profile` keeps on the list, or only the hidden ones."""
    hidden_courses = CourseRole.objects.filter(
        user=profile, is_hidden_in_list=True
    ).values("course_id")
    if hidden:
        return queryset.filter(pk__in=hidden_courses)
    return queryset.exclude(pk__in=hidden_courses)


def order_my_courses(queryset, profile):
    """The member's order. Courses joined since the last save come first, newest
    first, so a new course is never buried below an old arrangement."""
    position = CourseRole.objects.filter(user=profile, course=OuterRef("pk")).values(
        "list_position"
    )[:1]
    return queryset.annotate(my_position=Subquery(position)).order_by(
        F("my_position").asc(nulls_first=True), "-id"
    )


def set_course_hidden(profile, course, hidden):
    """Returns False when `profile` is not a member of `course`."""
    roles = CourseRole.objects.filter(user=profile, course=course)
    if not roles.exists():
        return False
    roles.update(is_hidden_in_list=hidden)
    return True


@transaction.atomic
def save_my_course_order(profile, course_ids):
    """Save the order of `course_ids`. Courses not listed (hidden, or filtered
    out of the page) keep their places."""
    roles = list(
        CourseRole.objects.select_for_update()
        .filter(user=profile)
        .order_by(F("list_position").asc(nulls_first=True), "-course_id")
    )
    by_course = {role.course_id: role for role in roles}
    picked = [cid for cid in dict.fromkeys(course_ids) if cid in by_course]
    if not picked:
        return
    changed = []
    for position, cid in enumerate(merge_order(list(by_course), picked), start=1):
        role = by_course[cid]
        if role.list_position != position:
            role.list_position = position
            changed.append(role)
    CourseRole.objects.bulk_update(changed, ["list_position"])


def reset_my_course_order(profile):
    CourseRole.objects.filter(user=profile).update(list_position=None)
