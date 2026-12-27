from datetime import timedelta

from celery import shared_task
from django.utils import timezone

from judge.utils.quiz_paper_sessions import finalize_due_sessions


@shared_task(ignore_result=True)
def close_expired_quiz_papers():
    # A whole exam room can run out of time at once.
    for _ in range(20):
        if finalize_due_sessions() < 100:
            break
    from judge.models import QuizPaperJob

    # Results nobody came back for.
    QuizPaperJob.objects.filter(
        created__lt=timezone.now() - timedelta(hours=1)
    ).delete()


@shared_task(ignore_result=True, soft_time_limit=280, time_limit=300)
def run_quiz_job(pk):
    from judge.views.quiz_paper import run_job

    run_job(pk)
