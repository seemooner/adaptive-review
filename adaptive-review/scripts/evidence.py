"""Shared evidence and grading-revision helpers for progress validation and merge."""
from datetime import datetime, timedelta

MASTERY_RANK = {
    "untested": 0,
    "weak": 1,
    "developing": 2,
    "proficient": 3,
    "mastered": 4,
}

EVAL_SOURCES = (
    "deterministic",
    "model_single",
    "model_audited",
    "human_verified",
    "self_reported",
    "legacy_unknown",
)

GRADING_STATUSES = (
    "ungraded",
    "provisional",
    "verified",
    "disputed",
    "superseded",
)

EXPOSURE_PHASES = (
    "none",
    "pre_submit",
    "post_submit",
    "unknown",
)


def parse_iso_datetime(s):
    """Parse an ISO-8601 timestamp string, accepting trailing 'Z'."""
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _is_real_number(val):
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def collect_exposed(attempts):
    """Collect (question_id, round) pairs where the answer was revealed (1.2 semantics)."""
    return {
        (a["question_id"], a["round"])
        for a in attempts
        if a.get("answer_revealed")
    }


VERIFIED_SOURCES = frozenset(("deterministic", "human_verified", "model_audited"))


def check_grading_flags(source, status, revealed=False, phase=None):
    if status == "verified" and source not in VERIFIED_SOURCES:
        raise ValueError("评分来源不足以证明核验")
    if revealed and phase == "none":
        raise ValueError("已揭题但曝光阶段为未曝光")


def collect_exposure_map(attempts, *, schema_version="1.2"):
    """Build phase-aware exposure maps separating pre/unknown vs post_submit exposure."""
    pre_or_unknown = {}
    post_submit = {}
    for a in attempts:
        qid = a["question_id"]
        rnd = a["round"]
        phase = a.get("exposure_phase")
        if schema_version == "1.2" or phase in (None, "none"):
            if a.get("answer_revealed"):
                prev = pre_or_unknown.get(qid)
                pre_or_unknown[qid] = rnd if prev is None else min(prev, rnd)
        elif phase in ("pre_submit", "unknown"):
            prev = pre_or_unknown.get(qid)
            pre_or_unknown[qid] = rnd if prev is None else min(prev, rnd)
        elif phase == "post_submit":
            prev = post_submit.get(qid)
            post_submit[qid] = rnd if prev is None else min(prev, rnd)
    return {"pre_or_unknown": pre_or_unknown, "post_submit": post_submit}


def is_exposure_blocked(question_id, round_num, exposure_map):
    """Return True if prior or same-round exposure blocks independent evidence."""
    pre = exposure_map["pre_or_unknown"].get(question_id)
    if pre is not None and pre <= round_num:
        return True
    post = exposure_map["post_submit"].get(question_id)
    if post is not None and post < round_num:
        return True
    return False


def resolve_grading_revisions(revisions, attempts_by_id, questions_by_id=None):
    """Validate and topologically resolve append-only grading revision chains."""
    if not revisions:
        return {"active_by_attempt": {}, "superseded_ids": set(), "chains": {}}
    if not isinstance(revisions, list):
        raise ValueError("评分修订列表格式错误")

    seen_ids = set()
    by_attempt = {}
    for rev in revisions:
        if not isinstance(rev, dict):
            raise ValueError("评分修订条目须为对象")
        rid = rev.get("revision_id")
        aid = rev.get("attempt_id")
        if not isinstance(rid, str) or not rid.strip():
            raise ValueError("修订 ID 缺失或无效")
        if rid in seen_ids:
            raise ValueError(f"重复修订 ID: {rid}")
        check_grading_flags(rev.get("eval_source"), rev.get("grading_status"))
        seen_ids.add(rid)
        if aid not in attempts_by_id:
            raise ValueError(f"修订指向不存在的作答: {aid}")
        att = attempts_by_id[aid]
        if att["status"] not in ("submitted", "retested"):
            raise ValueError(f"未评分作答不可挂载评分修订: {aid}")
        score = rev.get("score")
        max_score = rev.get("max_score")
        if not _is_real_number(score) or not _is_real_number(max_score):
            raise ValueError(f"修订分值无效: {rid}")
        if questions_by_id is not None:
            pts = questions_by_id[att["question_id"]]["points"]
            if not (0 <= score <= pts == max_score):
                raise ValueError(f"修订分值越界: {rid}")
        elif not (0 <= score <= max_score):
            raise ValueError(f"修订分值越界: {rid}")
        by_attempt.setdefault(aid, []).append(rev)

    active_by_attempt = {}
    superseded_ids = set()
    chains = {}
    for aid, revs in by_attempt.items():
        by_rev_id = {r["revision_id"]: r for r in revs}
        roots = [r for r in revs if r.get("supersedes") is None]
        if len(roots) != 1:
            raise ValueError(f"作答 {aid} 的修订链须有且仅有一条根修订")
        children = {}
        for r in revs:
            parent = r.get("supersedes")
            if parent is None:
                continue
            if parent == r["revision_id"]:
                raise ValueError(f"修订链存在自环: {r['revision_id']}")
            if parent not in by_rev_id:
                raise ValueError(f"修订链悬空或跨作答引用: {r['revision_id']} -> {parent}")
            if parent in children:
                raise ValueError(f"修订链存在分叉冲突: {parent}")
            children[parent] = r
        chain = []
        visited = set()
        curr = roots[0]
        while curr is not None:
            cid = curr["revision_id"]
            if cid in visited:
                raise ValueError(f"修订链存在循环: {cid}")
            visited.add(cid)
            chain.append(curr)
            curr = children.get(cid)
        if len(visited) != len(revs):
            raise ValueError(f"作答 {aid} 的修订链存在循环或孤立节点")
        active_by_attempt[aid] = chain[-1]
        superseded_ids.update(r["revision_id"] for r in chain[:-1])
        chains[aid] = chain

    return {
        "active_by_attempt": active_by_attempt,
        "superseded_ids": superseded_ids,
        "chains": chains,
    }


def effective_attempt_grading(attempt, active_rev=None):
    """Return effective grading fields from active revision or attempt snapshot."""
    if active_rev is not None:
        return {
            "score": active_rev.get("score"),
            "max_score": active_rev.get("max_score"),
            "eval_source": active_rev.get("eval_source"),
            "grading_status": active_rev.get("grading_status"),
            "grading_basis": (
                active_rev.get("grading_basis")
                if active_rev.get("grading_basis") is not None
                else attempt.get("grading_basis")
            ),
        }
    return {
        "score": attempt.get("score"),
        "max_score": attempt.get("max_score"),
        "eval_source": attempt.get("eval_source"),
        "grading_status": attempt.get("grading_status"),
        "grading_basis": attempt.get("grading_basis"),
    }


def _delayed_from(items):
    return [
        b
        for b in items
        if b[2] and any(b[0] - a[0] >= timedelta(days=1) and a[1] != b[1] for a in items)
    ]


def evaluate_topic_evidence(
    topic,
    attempts_by_id,
    questions_by_id,
    exposed,
    *,
    revisions=None,
    schema_version="1.2",
):
    """Evaluate a topic's declared evidence without mutating inputs."""
    resolved = resolve_grading_revisions(revisions, attempts_by_id, questions_by_id)
    active_by_attempt = resolved["active_by_attempt"]
    superseded_revision_ids = sorted(resolved["superseded_ids"])

    def _blocked(qid, rnd):
        if isinstance(exposed, dict):
            return is_exposure_blocked(qid, rnd, exposed)
        return any(q == qid and r <= rnd for q, r in exposed)

    invalid_refs = []
    good = []
    verified_good = []
    legacy_good = []
    pending_review_attempt_ids = []
    provisional_attempt_ids = []
    disputed_attempt_ids = []
    disputed_seen = set()

    if schema_version == "1.3":
        for aid, a in attempts_by_id.items():
            if topic["id"] not in questions_by_id[a["question_id"]]["topic_ids"]:
                continue
            eff = effective_attempt_grading(a, active_by_attempt.get(aid))
            if eff["grading_status"] == "disputed" and aid not in disputed_seen:
                disputed_seen.add(aid)
                disputed_attempt_ids.append(aid)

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

        eff = effective_attempt_grading(a, active_by_attempt.get(aid))
        max_score = eff["max_score"]
        score = eff["score"]
        ev_source = eff["eval_source"]
        ev_status = eff["grading_status"]

        if schema_version == "1.3":
            if ev_status == "disputed":
                if aid not in disputed_seen:
                    disputed_seen.add(aid)
                    disputed_attempt_ids.append(aid)
                continue
            if ev_status in ("ungraded", "superseded") or ev_source == "self_reported":
                continue
            if ev_status == "provisional" and ev_source != "legacy_unknown":
                provisional_attempt_ids.append(aid)
                continue

        eligible = (
            not _blocked(a["question_id"], a["round"])
            and a["hint_level"] == 0
            and _is_real_number(max_score)
            and max_score > 0
            and _is_real_number(score)
            and score == max_score
            and bool(a["original_answer"].strip())
        )
        if not eligible:
            continue

        entry = (
            parse_iso_datetime(a["submitted_at"]),
            a["question_id"],
            a.get("delayed_variant", False),
            aid,
        )
        if schema_version == "1.3":
            if ev_status == "verified" and ev_source in VERIFIED_SOURCES:
                verified_good.append(entry)
                good.append(entry)
            elif ev_source == "legacy_unknown" and ev_status == "provisional":
                legacy_good.append(entry)
                pending_review_attempt_ids.append(aid)
                good.append(entry)
        else:
            good.append(entry)

    delayed = _delayed_from(good)
    verified_delayed = _delayed_from(verified_good)
    max_supported_mastery = (
        "mastered" if delayed else "proficient" if good else "developing"
    )
    max_verified_mastery = (
        "mastered" if verified_delayed else "proficient" if verified_good else "developing"
    )
    return {
        "invalid_refs": invalid_refs,
        "good": good,
        "delayed": delayed,
        "verified_good": verified_good,
        "legacy_good": legacy_good,
        "verified_delayed": verified_delayed,
        "independent_success_count": len(good),
        "delayed_success_count": len(delayed),
        "last_independent_success_at": max((b[0] for b in good), default=None),
        "last_delayed_test_at": max((b[0] for b in delayed), default=None),
        "max_supported_mastery": max_supported_mastery,
        "max_verified_mastery": max_verified_mastery,
        "pending_review_attempt_ids": pending_review_attempt_ids,
        "provisional_attempt_ids": provisional_attempt_ids,
        "disputed_attempt_ids": disputed_attempt_ids,
        "has_disputed": bool(disputed_attempt_ids),
        "superseded_revision_ids": superseded_revision_ids,
    }


def validate_topic_evidence(
    topic,
    attempts_by_id,
    questions_by_id,
    exposed,
    *,
    revisions=None,
    schema_version="1.2",
):
    """Validate declared topic mastery, counts, and timestamps without mutating topic."""
    ev = evaluate_topic_evidence(
        topic,
        attempts_by_id,
        questions_by_id,
        exposed,
        revisions=revisions,
        schema_version=schema_version,
    )
    if ev["invalid_refs"]:
        raise ValueError("无效证据")
    if schema_version == "1.3":
        disputed_set = set(ev["disputed_attempt_ids"])
        if any(aid in disputed_set for aid in topic.get("evidence_attempt_ids", [])):
            raise ValueError("争议作答不可作为有效证据")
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


def recompute_topic_state(
    topic,
    attempts_by_id,
    questions_by_id,
    exposed,
    *,
    revisions=None,
    schema_version="1.2",
    allow_downgrade=False,
):
    """Recompute existing optional evidence stats/timestamps on topic in place."""
    ev = evaluate_topic_evidence(
        topic,
        attempts_by_id,
        questions_by_id,
        exposed,
        revisions=revisions,
        schema_version=schema_version,
    )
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
    if allow_downgrade and MASTERY_RANK[topic["mastery"]] > MASTERY_RANK[ev["max_supported_mastery"]]:
        ev["downgraded_from"] = topic["mastery"]
        ev["downgrade_reason"] = "有效证据不足，已按当前生效修订回退掌握度"
        topic["mastery"] = ev["max_supported_mastery"]
    return ev
