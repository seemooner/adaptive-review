"""Shared evidence evaluation helpers for progress validation and merge."""
from datetime import datetime, timedelta

MASTERY_RANK = {
    "untested": 0,
    "weak": 1,
    "developing": 2,
    "proficient": 3,
    "mastered": 4,
}


def parse_iso_datetime(s):
    """Parse an ISO-8601 timestamp string, accepting trailing 'Z'."""
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def collect_exposed(attempts):
    """Collect (question_id, round) pairs where the answer was revealed."""
    return {
        (a["question_id"], a["round"])
        for a in attempts
        if a.get("answer_revealed")
    }


def evaluate_topic_evidence(topic, attempts_by_id, questions_by_id, exposed):
    """Evaluate a topic's declared evidence without mutating inputs."""
    invalid_refs = []
    good = []
    for aid in topic.get("evidence_attempt_ids", []):
        a = attempts_by_id.get(aid)
        if (
            not a
            or topic["id"] not in questions_by_id[a["question_id"]]["topic_ids"]
            or a["status"] not in ("submitted", "retested")
            or a.get("invalidated")
        ):
            invalid_refs.append(aid)
            continue
        max_score = a.get("max_score")
        score = a.get("score")
        if (
            not any(q == a["question_id"] and r <= a["round"] for q, r in exposed)
            and a["hint_level"] == 0
            and isinstance(max_score, (int, float))
            and not isinstance(max_score, bool)
            and max_score > 0
            and isinstance(score, (int, float))
            and not isinstance(score, bool)
            and score == max_score
            and a["original_answer"].strip()
        ):
            good.append(
                (
                    parse_iso_datetime(a["submitted_at"]),
                    a["question_id"],
                    a.get("delayed_variant", False),
                    aid,
                )
            )
    delayed = [
        b
        for b in good
        if b[2] and any(b[0] - a[0] >= timedelta(days=1) and a[1] != b[1] for a in good)
    ]
    max_supported_mastery = (
        "mastered" if delayed else "proficient" if good else "developing"
    )
    return {
        "invalid_refs": invalid_refs,
        "good": good,
        "delayed": delayed,
        "independent_success_count": len(good),
        "delayed_success_count": len(delayed),
        "last_independent_success_at": max((b[0] for b in good), default=None),
        "last_delayed_test_at": max((b[0] for b in delayed), default=None),
        "max_supported_mastery": max_supported_mastery,
    }


def validate_topic_evidence(topic, attempts_by_id, questions_by_id, exposed):
    """Validate declared topic mastery, counts, and timestamps without mutating topic."""
    ev = evaluate_topic_evidence(topic, attempts_by_id, questions_by_id, exposed)
    if ev["invalid_refs"]:
        raise ValueError("无效证据")
    if topic["mastery"] == "mastered" and not ev["delayed"]:
        raise ValueError("缺跨日独立变式证据")
    if topic["mastery"] == "proficient" and not ev["good"]:
        raise ValueError("缺独立成功证据")
    for k in ("last_independent_success_at", "last_delayed_test_at"):
        if k in topic:
            declared = parse_iso_datetime(topic[k]) if topic[k] else None
            if declared != ev[k]:
                raise ValueError("日期与有效证据不符")
    for k in ("independent_success_count", "delayed_success_count"):
        if k in topic and topic[k] != ev[k]:
            raise ValueError("统计与证据不符")
    return ev


def recompute_topic_state(topic, attempts_by_id, questions_by_id, exposed):
    """Recompute existing optional evidence stats/timestamps on topic in place."""
    ev = evaluate_topic_evidence(topic, attempts_by_id, questions_by_id, exposed)
    if "independent_success_count" in topic:
        topic["independent_success_count"] = ev["independent_success_count"]
    if "delayed_success_count" in topic:
        topic["delayed_success_count"] = ev["delayed_success_count"]
    if "last_independent_success_at" in topic:
        ts = ev["last_independent_success_at"]
        topic["last_independent_success_at"] = ts.isoformat() if ts else None
    if "last_delayed_test_at" in topic:
        ts = ev["last_delayed_test_at"]
        topic["last_delayed_test_at"] = ts.isoformat() if ts else None
    return ev
