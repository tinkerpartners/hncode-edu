"""Which lesson "Continue learning" opens."""

# Same tolerance as the prerequisite check in course_prerequisites.py.
COMPLETE_PERCENTAGE = 100 - 0.01


def pick_resume_lesson(lessons, progress, lock_status, last_lesson_id=None):
    """
    Pick the lesson a student should go on with.

    That is the lesson opened last while it is unfinished, else the next
    unfinished one after it, else an earlier one that was skipped. Lessons the
    student cannot open are never picked.

    A lesson without problems and quizzes has nothing to finish. It is offered
    when the student has not reached it yet, and kept while it is the lesson
    opened last, but it never sends the student back.

    "resume_percentage", where given, replaces "percentage": it counts quizzes the
    student can no longer take as done, so a used-up exam does not hold them.

    Args:
        lessons: the course's visible lessons, in order
        progress: {lesson_id: {"achieved_points", "total_points", "percentage"}}
        lock_status: {lesson_id: is_locked}
        last_lesson_id: the lesson opened last, if known

    Returns:
        CourseLesson or None when nothing is left that the student can open
    """
    lessons = list(lessons)

    def is_graded(lesson):
        return bool(progress[lesson.id]["total_points"])

    def get_percentage(lesson):
        row = progress[lesson.id]
        return row.get("resume_percentage", row["percentage"])

    def is_open(lesson):
        return not lock_status.get(lesson.id, False)

    def is_unfinished(lesson):
        return is_open(lesson) and not (
            is_graded(lesson) and get_percentage(lesson) >= COMPLETE_PERCENTAGE
        )

    last = next(
        (i for i, lesson in enumerate(lessons) if lesson.id == last_lesson_id), None
    )
    if last is None:
        # Visits were not recorded before, or the lesson is hidden now: go on
        # from the furthest lesson with any points.
        last = max(
            (
                i
                for i, lesson in enumerate(lessons)
                if progress[lesson.id]["achieved_points"] > 0
            ),
            default=-1,
        )

    remaining = [lesson for lesson in lessons[last + 1 :] if is_unfinished(lesson)] + [
        lesson
        for lesson in lessons[: max(last, 0)]
        if is_graded(lesson) and is_unfinished(lesson)
    ]
    if last >= 0 and is_unfinished(lessons[last]):
        if is_graded(lessons[last]) or remaining:
            return lessons[last]
    return remaining[0] if remaining else None
