"""How a class answered each question of a paper."""

from collections import Counter
from decimal import Decimal

from judge.utils.quiz_paper import PaperError, questions
from judge.utils.quiz_paper_import import key_label


def question_stats(version, sessions):
    """Never combine scores or choices from different published contents."""
    rows, index, number = [], {}, 0
    for qid, sid, question in questions(version.data):
        number += 1
        row = {
            "qid": qid,
            "number": number,
            "section": sid,
            "kind": question["kind"],
            "body": question["body"],
            "points": Decimal(question["points"]),
            "key": key_label(question),
            "answered": 0,
            "graded": 0,
            "full": 0,
            "zero": 0,
            "earned": Decimal(0),
            "picks": Counter(),
            "question": question,
        }
        rows.append(row)
        index[qid] = row
    total = 0
    for session in sessions:
        if session.version_id != version.pk:
            raise PaperError("Chọn một phiên bản để thống kê các lượt làm tương ứng.")
        total += 1
        results = session.results.get("questions", {})
        for qid, row in index.items():
            if qid not in results:
                continue
            answer = session.answers.get(qid)
            if answer:
                row["answered"] += 1
                _count(row, answer)
            if results[qid] is None:
                continue
            earned = Decimal(results[qid])
            row["graded"] += 1
            row["earned"] += earned
            row["full"] += earned >= row["points"]
            row["zero"] += earned == 0
    for row in rows:
        _finish(row)
    return {"rows": rows, "total": total}


def _count(row, answer):
    kind = row["kind"]
    if kind in {"MC", "MA", "TF"}:
        row["picks"].update(answer)
    elif kind == "TG":
        key = row["question"]["key"]
        row["picks"].update(k for k, v in answer.items() if key.get(k) == v)
    elif kind in {"SA", "NU"}:
        row["picks"][" ".join(str(answer).split())[:60]] += 1


def _finish(row):
    question, done = row.pop("question"), row["graded"]
    row["rate"] = round(100 * float(row["full"]) / done) if done else None
    possible = row["points"] * done
    row["mean"] = round(100 * float(row["earned"] / possible)) if possible else None
    row["blank"] = max(0, done - row["answered"])
    picks = row.pop("picks")
    key = question.get("key")
    bars = []
    if row["kind"] in {"MC", "MA", "TF", "TG"}:
        for at, option in enumerate(question["options"]):
            count = picks.get(option["id"], 0)
            if row["kind"] == "TG":
                label, right = option["id"] + ")", True
            elif row["kind"] == "TF":
                label, right = option["text"], option["id"] in key
            else:
                label, right = chr(65 + at), option["id"] in key
            share = round(100 * count / row["answered"]) if row["answered"] else 0
            bars.append(
                {"label": label, "count": count, "share": share, "right": right}
            )
    elif row["kind"] in {"SA", "NU"}:
        for text, count in picks.most_common(4):
            share = round(100 * count / row["answered"]) if row["answered"] else 0
            bars.append({"label": text, "count": count, "share": share, "right": False})
    row["bars"] = bars
    row["suspect"] = _suspect(row, bars)


def _suspect(row, bars):
    """A wrong choice that most people agree on deserves a second look."""
    if row["answered"] < 5 or row["rate"] is None:
        return False
    if row["kind"] in {"MC", "TF"}:
        wrong = max((b["share"] for b in bars if not b["right"]), default=0)
        right = max((b["share"] for b in bars if b["right"]), default=0)
        return wrong >= 50 and wrong > right
    if row["kind"] in {"SA", "NU"}:
        return row["rate"] < 30 and bool(bars) and bars[0]["share"] >= 50
    return row["rate"] <= 5
