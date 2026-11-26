"""Shared Quiz listings for both Contest pages."""

from django.db.models import Count, F, IntegerField, OuterRef, Subquery, Window
from django.db.models.functions import Coalesce, RowNumber

from judge.models import (
    ContestProblem,
    QuizAttempt,
    QuizPaperSession,
    QuizPaperVersion,
    QuizQuestionAssignment,
)


def quiz_listing(request, contest):
    version_size = QuizPaperVersion.objects.filter(quiz_id=OuterRef("quiz_id"))
    ordinary_size = (
        QuizQuestionAssignment.objects.filter(quiz_id=OuterRef("quiz_id"))
        .order_by()
        .values("quiz_id")
        .annotate(total=Count("pk"))
    )
    rows = list(
        ContestProblem.objects.filter(contest=contest, quiz__isnull=False)
        .select_related("quiz")
        .annotate(
            question_count=Coalesce(
                F("paper_delivery__version__question_count"),
                Subquery(version_size.values("question_count")[:1]),
                Subquery(ordinary_size.values("total")[:1]),
                0,
                output_field=IntegerField(),
            )
        )
        .order_by("order")
    )
    participation = getattr(request, "participation", None)
    participating = (
        getattr(request, "in_contest", False)
        and participation is not None
        and participation.contest_id == contest.pk
    )
    user_data = _attempt_data(rows, participation) if participating and rows else {}
    context = {
        "contest_quizzes": rows,
        "result_hidden_contest_quiz_ids": {
            row.pk for row in rows if row.is_result_hidden
        },
        "quiz_user_data": user_data,
    }

    papers = [row for row in rows if row.quiz.is_sectioned]
    if papers:
        context["contest_papers"] = _paper_entries(
            request, contest, papers, participation if participating else None
        )
    return context


def _attempt_data(rows, participation):
    weights = {row.quiz_id: row.points for row in rows}
    attempts = (
        QuizAttempt.objects.filter(
            contest_participation=participation,
            user_id=participation.user_id,
            quiz_id__in=weights,
            is_submitted=True,
        )
        .annotate(
            attempt_count=Window(Count("pk"), partition_by=[F("quiz_id")]),
            best=Window(
                RowNumber(),
                partition_by=[F("quiz_id")],
                order_by=[F("score").desc(), F("pk").desc()],
            ),
        )
        .filter(best=1)
        .order_by()
        .values("quiz_id", "pk", "attempt_count", "score", "max_score")
    )
    result = {
        quiz_id: {"best_score": None, "best_attempt_id": None, "attempt_count": 0}
        for quiz_id in weights
    }
    for attempt in attempts:
        quiz_id = attempt["quiz_id"]
        score = attempt["score"]
        total = attempt["max_score"]
        result[quiz_id] = {
            "best_score": (
                float(score / total) * weights[quiz_id]
                if score is not None and total
                else None
            ),
            "best_attempt_id": attempt["pk"],
            "attempt_count": attempt["attempt_count"],
        }
    return result


def _paper_entries(request, contest, papers, participation):
    sessions = {}
    live = (
        participation is not None
        and not participation.spectate
        and not participation.ended
    )
    if request.user.is_authenticated and (live or contest.ended):
        queries = QuizPaperSession.objects.filter(
            attempt__contest_participation__contest=contest,
            **(
                {"attempt__contest_participation": participation}
                if participation is not None
                else {}
            ),
            attempt__user=request.profile,
            attempt__quiz_id__in=[row.quiz_id for row in papers],
        )
        for row in queries.order_by("pk").values(
            "attempt__quiz_id", "pk", "finished_at", "version__question_count"
        ):
            sessions[row["attempt__quiz_id"]] = row

    entries = {}
    for item in papers:
        session = sessions.get(item.quiz_id)
        entry = {
            "item": item,
            "count": (
                session["version__question_count"] if session else item.question_count
            ),
        }
        if session and session["finished_at"]:
            entry.update(status="Đã nộp", session=session["pk"], action="result")
        elif live and participation.is_disqualified:
            entry.update(status="Lượt thi đã bị khóa")
        elif live and session:
            entry.update(status="Đang làm", session=session["pk"], action="take")
        elif live and item.question_count:
            entry.update(status="Chưa bắt đầu", action="intro")
        elif contest.ended:
            entry.update(status="Ca thi đã kết thúc")
        elif not contest.can_join:
            entry.update(status="Chưa đến giờ thi")
        elif item.question_count:
            entry.update(status="Tham gia Contest để làm bài")
        else:
            entry.update(status="Đề chưa được phát hành")
        entries[item.quiz_id] = entry
    return entries
