from django.db.models import Q
from django.db.models.signals import post_save, post_delete, pre_delete
from django.dispatch import receiver

from judge.models import CourseContest
from judge.models.course import (
    Course,
    CourseLesson,
    CourseLessonPrerequisite,
    CourseLessonProblem,
    CourseRole,
    get_course_role_profile_ids,
)
from judge.utils.course_prerequisites import mark_course_for_recalculation


@receiver(post_delete, sender=CourseContest)
def course_contest_delete(sender, instance, **kwargs):
    instance.contest.delete()


@receiver([post_save, post_delete], sender=CourseLessonProblem)
def invalidate_lesson_problems_cache(sender, instance, **kwargs):
    """Invalidate the cached problems and scores list when a CourseLessonProblem is saved or deleted."""
    if instance.lesson_id:
        CourseLesson.get_problems_and_scores.dirty(instance.lesson_id)


@receiver([post_save, post_delete], sender=CourseRole)
def invalidate_course_role_cache(sender, instance, **kwargs):
    """Invalidate the cached course role profile IDs when a CourseRole is saved or deleted."""
    if instance.course_id and instance.role:
        get_course_role_profile_ids.dirty(instance.course_id, instance.role)


# Prerequisites refer to lessons by order, and a new lesson takes the highest order
# plus one. Those of a deleted lesson must go with it, or the next lesson gets them.
# Signals, because admin and queryset deletes do not call CourseLesson.delete().
@receiver(pre_delete, sender=CourseLesson)
def lock_deleted_lesson_order(sender, instance, **kwargs):
    # Same lock order as reorder_lessons(): the course, then its lessons.
    Course.objects.select_for_update().filter(pk=instance.course_id).first()
    # The lessons may have been rearranged since this instance was loaded.
    instance._deleted_order = (
        CourseLesson.objects.select_for_update()
        .filter(pk=instance.pk)
        .values_list("order", flat=True)
        .first()
    )


@receiver(post_delete, sender=CourseLesson)
def delete_lesson_prerequisites(sender, instance, **kwargs):
    order = instance._deleted_order
    if (
        order is None
        # Old data can hold two lessons with one order: the other one keeps them.
        or CourseLesson.objects.filter(
            course_id=instance.course_id, order=order
        ).exists()
    ):
        return
    deleted, _ = CourseLessonPrerequisite.objects.filter(
        Q(source_order=order) | Q(target_order=order), course_id=instance.course_id
    ).delete()
    if deleted:
        mark_course_for_recalculation(instance.course_id)
