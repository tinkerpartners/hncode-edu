"""Display order of courses: one order for every list, one per exam tag.

Numbers go 10, 20, 30... after each save. A course without a number (0 for
the shared order, no row for an exam) comes after the numbered ones, by name.
"""

from django.db import transaction
from django.db.models import Case, F, IntegerField, OuterRef, Subquery, Value, When

from judge.models import Course, CourseTag, CourseTagOrder

STEP = 10
# A sort page lists every course of a tab at once; past this it is not usable.
MAX_SORTED_COURSES = 500


def can_order_courses(user):
    return user.is_authenticated and (
        user.is_superuser or user.has_perm("judge.order_courses")
    )


def order_courses(queryset, exam=None):
    """Sort `queryset` by the order of `exam`, or by the shared order."""
    if exam is not None:
        position = CourseTagOrder.objects.filter(
            tag=exam, course=OuterRef("pk")
        ).values("order")[:1]
        return queryset.annotate(
            exam_position=Subquery(position, output_field=IntegerField())
        ).order_by(F("exam_position").asc(nulls_last=True), "name", "-id")
    return queryset.annotate(
        unnumbered=Case(
            When(featured_order=0, then=Value(1)),
            default=Value(0),
            output_field=IntegerField(),
        )
    ).order_by("unnumbered", "featured_order", "name", "-id")


def merge_order(current, picked):
    """Put `picked` in its new order into the places it holds in `current`.

    Courses that were not picked keep their places, so sorting a filtered
    list only swaps the courses on screen.
    """
    chosen = set(picked)
    picked_iter = iter(picked)
    return [next(picked_iter) if cid in chosen else cid for cid in current]


def _current_order(numbered, picked, names):
    """Numbered courses first, then picked courses without a number, by name."""
    rest = sorted(
        (cid for cid in picked if cid not in numbered),
        key=lambda cid: (names[cid], -cid),
    )
    ranked = sorted(numbered, key=lambda cid: (numbered[cid], names[cid], -cid))
    return ranked + rest


@transaction.atomic
def save_course_order(course_ids, exam=None):
    """Save the order of the courses in `course_ids`.

    With `exam`, only courses carrying that tag count and the exam's own
    order is written; otherwise the shared order (`Course.featured_order`).
    Returns the number of courses whose number changed.
    """
    picked = list(dict.fromkeys(course_ids))
    courses = Course.objects.select_for_update()
    if exam is None:
        rows = courses.filter(pk__in=picked) | courses.filter(featured_order__gt=0)
        info = {c.pk: c for c in rows.only("id", "name", "featured_order")}
        numbered = {
            cid: c.featured_order for cid, c in info.items() if c.featured_order
        }
    else:
        info = {
            c.pk: c
            for c in courses.filter(tags=exam).only("id", "name", "featured_order")
        }
        existing = {
            row.course_id: row
            for row in CourseTagOrder.objects.select_for_update().filter(tag=exam)
            if row.course_id in info
        }
        numbered = {cid: row.order for cid, row in existing.items()}

    picked = [cid for cid in picked if cid in info]
    if not picked:
        return 0
    names = {cid: info[cid].name for cid in info}
    final = merge_order(_current_order(numbered, picked, names), picked)
    wanted = {cid: (index + 1) * STEP for index, cid in enumerate(final)}

    if exam is None:
        changed = []
        for cid, number in wanted.items():
            if info[cid].featured_order != number:
                info[cid].featured_order = number
                changed.append(info[cid])
        Course.objects.bulk_update(changed, ["featured_order"])
        return len(changed)

    changed, created = [], []
    for cid, number in wanted.items():
        row = existing.get(cid)
        if row is None:
            created.append(CourseTagOrder(tag=exam, course_id=cid, order=number))
        elif row.order != number:
            row.order = number
            changed.append(row)
    CourseTagOrder.objects.bulk_update(changed, ["order"])
    CourseTagOrder.objects.bulk_create(created)
    return len(changed) + len(created)


def exam_tag(tags):
    """The one exam among the chosen tags, or None when there is none or many."""
    exams = [tag for tag in tags if tag.kind == CourseTag.Kind.EXAM]
    return exams[0] if len(exams) == 1 else None
