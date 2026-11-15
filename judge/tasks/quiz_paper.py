from celery import shared_task

from judge.utils.quiz_paper_sessions import finalize_due_sessions


@shared_task(ignore_result=True)
def close_expired_quiz_papers():
    finalize_due_sessions()
