"""Conflict-aware semantic merge for Adaptive Review 1.2 progress files."""
import argparse
import json
import sys
from copy import deepcopy
from evidence import (
    MASTERY_RANK,
    collect_exposed,
    collect_exposure_map,
    evaluate_topic_evidence,
    recompute_topic_state,
    resolve_grading_revisions,
)
from validate_progress import check, date, ensure_utf8_stdio, load, run, save, validate

SCORING_FIELDS = ("rubric_version", "public_rules", "target_points")
STATE_RANK = {None: 0, "draft": 1, "paused": 1, "pending": 2, "graded": 3, "archived": 4}
FREE_LIST_FIELDS = ("quick_notes", "unfinished_tasks", "wrong_question_ids", "legacy_notes", "corrections")


def _att_matches_rev(att, rev):
    return (
        att.get("score") == rev["score"]
        and att.get("max_score") == rev["max_score"]
        and att.get("eval_source") == rev["eval_source"]
        and att.get("grading_status") == rev["grading_status"]
        and (rev.get("grading_basis") is None or att.get("grading_basis") == rev["grading_basis"])
    )


def _att_immutable_fields(att):
    return {
        k: att.get(k)
        for k in (
            "id",
            "question_id",
            "round",
            "status",
            "original_answer",
            "hint_level",
            "answer_revealed",
            "exposure_phase",
            "submitted_at",
            "delayed_variant",
            "invalidated",
            "error_types",
            "feedback",
        )
    }


def _dedup_list(left_items, right_items):
    out = []
    dups = 0
    added = 0
    for item in left_items or []:
        if item not in out:
            out.append(deepcopy(item))
    for item in right_items or []:
        if item in out:
            dups += 1
        else:
            out.append(deepcopy(item))
            added += 1
    return out, added, dups


def _has_new_support(topic, attempts, questions, exposed, other_ids, *, revisions=None, schema_version="1.2"):
    """A shared old success cannot settle a new disagreement about mastery."""
    level = topic["mastery"]
    if level in ("proficient", "mastered"):
        ev = evaluate_topic_evidence(
            topic,
            attempts,
            questions,
            exposed,
            revisions=revisions,
            schema_version=schema_version,
        )
        if schema_version == "1.3":
            required = ev["verified_delayed"] if level == "mastered" else ev["verified_good"]
        else:
            required = ev["delayed"] if level == "mastered" else ev["good"]
        return any(aid not in other_ids for _, _, _, aid in required)
    # Lower levels can reflect an unsuccessful answer, but not an ungraded one.
    return any(
        aid not in other_ids
        and a["status"] in ("submitted", "retested")
        and not a.get("invalidated")
        and topic["id"] in questions[a["question_id"]]["topic_ids"]
        for aid, a in attempts.items()
    )


def plan_merge(left, right):
    """Plan a non-destructive semantic merge without mutating left or right."""
    l_doc = deepcopy(validate(left))
    r_doc = deepcopy(validate(right))
    conflicts = []
    duplicates = []
    added = {"topics": [], "quizzes": [], "attempts": [], "list_items": 0}

    for key in ("schema_version", "session_id"):
        if l_doc.get(key) != r_doc.get(key):
            conflicts.append(
                dict(
                    code=f"{key}_mismatch",
                    message=f"需要人工选择基准: {key}",
                    left=l_doc.get(key),
                    right=r_doc.get(key),
                )
            )

    l_meta = deepcopy(l_doc.get("meta") or {})
    r_meta = deepcopy(r_doc.get("meta") or {})
    merged_meta = deepcopy(l_meta)
    for key in (set(l_meta) | set(r_meta)) - {"updated_at", "completed_unit_ids"}:
        if l_meta.get(key) != r_meta.get(key):
            conflicts.append(
                dict(
                    code="meta_conflict",
                    message=f"需要人工选择基准: meta.{key}",
                    left=l_meta.get(key),
                    right=r_meta.get(key),
                )
            )
    merged_units, _, _ = _dedup_list(l_meta.get("completed_unit_ids"), r_meta.get("completed_unit_ids"))
    if "completed_unit_ids" in l_meta or "completed_unit_ids" in r_meta:
        merged_meta["completed_unit_ids"] = merged_units
    timestamps = [t for t in (l_meta.get("updated_at"), r_meta.get("updated_at")) if t]
    if timestamps:
        merged_meta["updated_at"] = max(timestamps, key=date)

    # Globally align quizzes across both active `quiz` and `quiz_history`.
    l_hist_ids = {q["id"] for q in l_doc["quiz_history"]}
    r_hist_ids = {q["id"] for q in r_doc["quiz_history"]}
    l_all = {q["id"]: q for q in l_doc["quiz_history"] + ([l_doc["quiz"]] if l_doc.get("quiz") else [])}
    r_all = {q["id"]: q for q in r_doc["quiz_history"] + ([r_doc["quiz"]] if r_doc.get("quiz") else [])}
    all_order = list(l_all.keys()) + [qid for qid in r_all.keys() if qid not in l_all]

    merged_quizzes = {}
    for qid in all_order:
        if qid in l_all and qid not in r_all:
            merged_quizzes[qid] = deepcopy(l_all[qid])
        elif qid in r_all and qid not in l_all:
            merged_quizzes[qid] = deepcopy(r_all[qid])
            added["quizzes"].append(qid)
        else:
            lq, rq = l_all[qid], r_all[qid]
            if (
                lq["revision"] != rq["revision"]
                or lq["question_order"] != rq["question_order"]
                or lq["questions"] != rq["questions"]
                or lq["feedback_mode"] != rq["feedback_mode"]
                or any(
                    k in lq and k in rq and lq[k] != rq[k]
                    for k in SCORING_FIELDS
                )
            ):
                conflicts.append(
                    dict(
                        code="quiz_conflict",
                        message=f"题组定义冲突: {qid}",
                        left=deepcopy(lq),
                        right=deepcopy(rq),
                    )
                )
                continue
            lr, rr = lq.get("current_round", 1), rq.get("current_round", 1)
            if (
                lr == rr
                and lq.get("submission_id")
                and rq.get("submission_id")
                and lq["submission_id"] != rq["submission_id"]
            ):
                conflicts.append(
                    dict(
                        code="receipt_conflict",
                        message=f"题组回执冲突: {qid} 第 {lr} 轮",
                        left=lq["submission_id"],
                        right=rq["submission_id"],
                    )
                )
                continue
            if (rr, STATE_RANK.get(rq.get("state"), 0)) > (lr, STATE_RANK.get(lq.get("state"), 0)):
                merged_quizzes[qid] = deepcopy(rq)
            else:
                merged_quizzes[qid] = deepcopy(lq)
            # Older archives may omit optional metadata. Keep the known value.
            for field in SCORING_FIELDS:
                if field in lq or field in rq:
                    merged_quizzes[qid][field] = lq.get(field, rq.get(field))
            if lq == rq:
                duplicates.append(dict(kind="quiz", id=qid))

    l_active_id = (l_doc.get("quiz") or {}).get("id")
    r_active_id = (r_doc.get("quiz") or {}).get("id")
    archived_ids = l_hist_ids | r_hist_ids
    candidates = [qid for qid in (l_active_id, r_active_id) if qid and qid not in archived_ids]
    unique_candidates = list(dict.fromkeys(candidates))
    if len(unique_candidates) > 1:
        conflicts.append(
            dict(
                code="active_quiz_conflict",
                message=f"需要人工选择基准: 存在两个不同未归档题组 {unique_candidates}",
                left=l_active_id,
                right=r_active_id,
            )
        )
        active_quiz_id = None
    elif len(unique_candidates) == 1:
        active_quiz_id = unique_candidates[0]
    else:
        active_quiz_id = None

    merged_quiz = deepcopy(merged_quizzes[active_quiz_id]) if active_quiz_id in merged_quizzes else None
    merged_history = [
        deepcopy(merged_quizzes[qid]) for qid in all_order if qid in merged_quizzes and qid != active_quiz_id
    ]

    ver = l_doc.get("schema_version")
    is_1_3 = ver == "1.3"
    merged_revisions = []
    if is_1_3 and not conflicts:
        l_revs = list(l_doc.get("grading_revisions") or [])
        r_revs = list(r_doc.get("grading_revisions") or [])
        rev_by_id = {}
        parent_owner = {}
        for side_revs in (l_revs, r_revs):
            for rev in side_revs:
                rid = rev["revision_id"]
                if rid in rev_by_id:
                    if rev_by_id[rid] == rev:
                        duplicates.append(dict(kind="revision", id=rid))
                    else:
                        conflicts.append(
                            dict(
                                code="revision_conflict",
                                message=f"评分修订 ID 冲突: {rid}",
                                left=deepcopy(rev_by_id[rid]),
                                right=deepcopy(rev),
                            )
                        )
                    continue
                pkey = (rev["attempt_id"], rev.get("supersedes"))
                if pkey in parent_owner and parent_owner[pkey]["revision_id"] != rid:
                    conflicts.append(
                        dict(
                            code="revision_conflict",
                            message=f"评分修订链分叉冲突: {rev['attempt_id']} / {rev.get('supersedes')}",
                            left=deepcopy(parent_owner[pkey]),
                            right=deepcopy(rev),
                        )
                    )
                    continue
                cp = deepcopy(rev)
                rev_by_id[rid] = cp
                parent_owner[pkey] = cp
                merged_revisions.append(cp)

    l_questions_by_id = {q["id"]: q for qz in l_all.values() for q in qz["questions"]}
    r_questions_by_id = {q["id"]: q for qz in r_all.values() for q in qz["questions"]}
    all_questions_by_id = {**l_questions_by_id, **r_questions_by_id}

    # Merge attempts by both id and (question_id, round); preserve both sides on conflict.
    merged_attempts = deepcopy(l_doc["attempts"])
    by_id = {a["id"]: a for a in merged_attempts}
    by_key = {(a["question_id"], a["round"]): a for a in merged_attempts}
    revised_aids = set()
    for ra in r_doc["attempts"]:
        key = (ra["question_id"], ra["round"])
        ex_id = by_id.get(ra["id"])
        ex_key = by_key.get(key)
        if ex_id is not None:
            if ex_id == ra:
                duplicates.append(dict(kind="attempt", id=ra["id"]))
            elif is_1_3 and not conflicts and _att_immutable_fields(ex_id) == _att_immutable_fields(ra):
                revs_for_aid = [rv for rv in merged_revisions if rv["attempt_id"] == ex_id["id"]]
                synced = False
                if revs_for_aid:
                    try:
                        res = resolve_grading_revisions(revs_for_aid, {ex_id["id"]: ex_id}, all_questions_by_id)
                        chain = res["chains"][ex_id["id"]]
                        tail = chain[-1]
                        if (
                            any(_att_matches_rev(ex_id, rv) for rv in chain)
                            and any(_att_matches_rev(ra, rv) for rv in chain)
                            and (_att_matches_rev(ex_id, tail) or _att_matches_rev(ra, tail))
                        ):
                            ex_id["score"] = tail["score"]
                            ex_id["max_score"] = tail["max_score"]
                            ex_id["eval_source"] = tail["eval_source"]
                            ex_id["grading_status"] = tail["grading_status"]
                            if tail.get("grading_basis") is not None:
                                ex_id["grading_basis"] = tail["grading_basis"]
                            revised_aids.add(ex_id["id"])
                            synced = True
                    except ValueError:
                        synced = False
                if not synced:
                    conflicts.append(
                        dict(
                            code="answer_conflict",
                            message=f"作答记录冲突: {ra['id']}",
                            left=deepcopy(ex_id),
                            right=deepcopy(ra),
                        )
                    )
            else:
                conflicts.append(
                    dict(
                        code="answer_conflict",
                        message=f"作答记录冲突: {ra['id']}",
                        left=deepcopy(ex_id),
                        right=deepcopy(ra),
                    )
                )
        elif ex_key is not None:
            conflicts.append(
                dict(
                    code="answer_conflict",
                    message=f"作答记录冲突: {ra['question_id']} 第 {ra['round']} 轮",
                    left=deepcopy(ex_key),
                    right=deepcopy(ra),
                )
            )
        else:
            cp = deepcopy(ra)
            merged_attempts.append(cp)
            by_id[cp["id"]] = cp
            by_key[key] = cp
            added["attempts"].append(cp["id"])

    active_rev_map = {}
    if is_1_3 and not conflicts and merged_revisions:
        try:
            active_rev_map = resolve_grading_revisions(merged_revisions, by_id, all_questions_by_id)["active_by_attempt"]
            for aid in active_rev_map:
                if aid in by_id and not _att_matches_rev(by_id[aid], active_rev_map[aid]):
                    conflicts.append(
                        dict(
                            code="revision_conflict",
                            message=f"作答快照与生效评分修订不一致: {aid}",
                            left=deepcopy(by_id[aid]),
                            right=deepcopy(active_rev_map[aid]),
                        )
                    )
        except ValueError as exc:
            conflicts.append(dict(code="revision_conflict", message=str(exc), left=None, right=None))

    # Merge topics by id (never pick mastery or scores by updated_at or blind rank max).
    l_attempts = {a["id"]: a for a in l_doc["attempts"]}
    r_attempts = {a["id"]: a for a in r_doc["attempts"]}
    l_revs_list = list(l_doc.get("grading_revisions") or []) if is_1_3 else None
    r_revs_list = list(r_doc.get("grading_revisions") or []) if is_1_3 else None
    if is_1_3:
        l_exposed = collect_exposure_map(l_attempts.values(), schema_version="1.3")
        r_exposed = collect_exposure_map(r_attempts.values(), schema_version="1.3")
    else:
        l_exposed = collect_exposed(l_attempts.values())
        r_exposed = collect_exposed(r_attempts.values())
    topics_by_id = {t["id"]: deepcopy(t) for t in l_doc["topics"]}
    topic_order = [t["id"] for t in l_doc["topics"]]
    topic_revised_ev = {}
    disputed_topics = {
        tid for a in merged_attempts if a.get("grading_status") == "disputed"
        for tid in all_questions_by_id[a["question_id"]]["topic_ids"]
    }
    for rt in r_doc["topics"]:
        tid = rt["id"]
        if tid not in topics_by_id:
            topics_by_id[tid] = deepcopy(rt)
            topic_order.append(tid)
            added["topics"].append(tid)
            continue
        lt = topics_by_id[tid]
        for field in ("name", "unit_id", "exam_priority", "prerequisites"):
            if lt.get(field) != rt.get(field):
                conflicts.append(
                    dict(
                        code="topic_conflict",
                        message=f"知识点冲突: {tid}.{field}",
                        left=lt.get(field),
                        right=rt.get(field),
                    )
                )
        l_ev = list(lt.get("evidence_attempt_ids") or [])
        r_ev = list(rt.get("evidence_attempt_ids") or [])
        l_shared_ev = {aid for aid in l_ev if aid in r_attempts}
        r_shared_ev = {aid for aid in r_ev if aid in l_attempts}
        shared_diff = l_shared_ev ^ r_shared_ev
        changed_support = set()
        level_changed = False
        if revised_aids.intersection(l_ev + r_ev):
            # Compare identical evidence IDs on both sides. A verifier change,
            # a hint or an unrelated correction cannot justify a higher level.
            common = dict(lt, evidence_attempt_ids=sorted(l_shared_ev | r_shared_ev))
            before = evaluate_topic_evidence(common, l_attempts, l_questions_by_id, l_exposed,
                                             revisions=l_revs_list, schema_version=ver)
            after = evaluate_topic_evidence(common, r_attempts, r_questions_by_id, r_exposed,
                                            revisions=r_revs_list, schema_version=ver)
            for key in ("good", "verified_good"):
                changed_support.update(revised_aids.intersection(
                    {item[3] for item in before[key]} ^ {item[3] for item in after[key]}))
            if changed_support:
                topic_revised_ev[tid] = True
                level = max((lt["mastery"], rt["mastery"]), key=MASTERY_RANK.get)
                if level in ("proficient", "mastered"):
                    key = "verified_delayed" if level == "mastered" else "verified_good"
                    level_changed = bool(before[key]) != bool(after[key])
        if not shared_diff <= changed_support:
            conflicts.append(
                dict(
                    code="evidence_conflict",
                    message=f"知识点证据冲突: {tid}",
                    left=l_ev,
                    right=r_ev,
                )
            )
        if lt["mastery"] != rt["mastery"]:
            if MASTERY_RANK[rt["mastery"]] > MASTERY_RANK[lt["mastery"]]:
                higher = rt
                supported = _has_new_support(
                    rt, r_attempts, r_questions_by_id, r_exposed, l_attempts,
                    revisions=r_revs_list, schema_version=ver,
                )
            else:
                higher = lt
                supported = _has_new_support(
                    lt, l_attempts, l_questions_by_id, l_exposed, r_attempts,
                    revisions=l_revs_list, schema_version=ver,
                )
            if tid in disputed_topics:
                # Keep all submissions but freeze automatic advancement until review.
                lt["mastery"] = min((lt["mastery"], rt["mastery"]), key=MASTERY_RANK.get)
            elif level_changed or supported:
                lt["mastery"] = higher["mastery"]
            else:
                conflicts.append(
                    dict(
                        code="mastery_conflict",
                        message=f"知识点掌握度冲突: {tid}",
                        left=lt["mastery"],
                        right=rt["mastery"],
                    )
                )
        ev, _, _ = _dedup_list(lt.get("evidence_attempt_ids"), rt.get("evidence_attempt_ids"))
        # A newer disputed revision retains the submission, never its older evidence link.
        ev = [aid for aid in ev if aid not in revised_aids or by_id[aid].get("grading_status") != "disputed"]
        if ev or "evidence_attempt_ids" in lt or "evidence_attempt_ids" in rt:
            lt["evidence_attempt_ids"] = ev
        for opt in ("independent_success_count", "delayed_success_count", "last_independent_success_at", "last_delayed_test_at"):
            if opt in rt and opt not in lt:
                lt[opt] = rt[opt]

    if conflicts:
        return {"added": added, "duplicates": duplicates, "conflicts": conflicts, "merged": None}

    questions_by_id = {q["id"]: q for qz in merged_history + ([merged_quiz] if merged_quiz else []) for q in qz["questions"]}
    attempts_by_id = {a["id"]: a for a in merged_attempts}
    if is_1_3:
        exposed = collect_exposure_map(merged_attempts, schema_version="1.3")
    else:
        exposed = collect_exposed(merged_attempts)
    merged_topics = []
    for tid in topic_order:
        t = topics_by_id[tid]
        try:
            ev = recompute_topic_state(
                t,
                attempts_by_id,
                questions_by_id,
                exposed,
                revisions=merged_revisions if is_1_3 else None,
                schema_version=ver,
                allow_downgrade=bool(is_1_3 and topic_revised_ev.get(tid)),
            )
        except ValueError as exc:
            conflicts.append(dict(code="revision_conflict", message=str(exc), left=None, right=None))
            continue
        disputed_in_ev = is_1_3 and any(aid in set(ev["disputed_attempt_ids"]) for aid in t.get("evidence_attempt_ids", []))
        if ev["invalid_refs"] or disputed_in_ev or MASTERY_RANK[t["mastery"]] > MASTERY_RANK[ev["max_supported_mastery"]]:
            conflicts.append(
                dict(
                    code="mastery_evidence_conflict",
                    message=f"合并后有效证据不支持当前掌握度: {tid}",
                    left=t["mastery"],
                    right=ev["max_supported_mastery"],
                )
            )
        merged_topics.append(t)

    if conflicts:
        return {"added": added, "duplicates": duplicates, "conflicts": conflicts, "merged": None}

    result = deepcopy(l_doc)
    result["meta"] = merged_meta
    result["topics"] = merged_topics
    result["quiz"] = merged_quiz
    result["quiz_history"] = merged_history
    result["attempts"] = merged_attempts
    if is_1_3 and ("grading_revisions" in l_doc or "grading_revisions" in r_doc or merged_revisions):
        result["grading_revisions"] = merged_revisions

    for field in FREE_LIST_FIELDS:
        if field in l_doc or field in r_doc:
            items, add_n, dup_n = _dedup_list(l_doc.get(field), r_doc.get(field))
            result[field] = items
            added["list_items"] += add_n
            if dup_n:
                duplicates.append(dict(kind=field, count=dup_n))

    if merged_quiz is None:
        result["cursor_question_id"] = None
    elif active_quiz_id == r_active_id and active_quiz_id != l_active_id:
        result["cursor_question_id"] = r_doc.get("cursor_question_id")
        result["next_action"] = r_doc["next_action"]
    # Otherwise the validated left cursor (including an explicit pause with no
    # question selected) still belongs to the same, unchanged question order.

    validated = validate(result)
    return {"added": added, "duplicates": duplicates, "conflicts": [], "merged": validated}


def merge(left, right):
    plan = plan_merge(left, right)
    if plan["conflicts"]:
        raise ValueError("; ".join(c["message"] for c in plan["conflicts"]))
    return plan["merged"]


def main():
    ensure_utf8_stdio()
    if "--preview" in sys.argv:
        parser = argparse.ArgumentParser(description="Preview conflict-aware progress merge")
        parser.add_argument("left")
        parser.add_argument("right")
        parser.add_argument("--preview", action="store_true")
        args = parser.parse_args()
        plan = plan_merge(load(args.left), load(args.right))
        print(json.dumps({k: plan[k] for k in ("added", "duplicates", "conflicts")}, ensure_ascii=False, indent=2))
        return
    if len(sys.argv) != 4:
        sys.exit("merge_progress.py A B OUT  (or: merge_progress.py A B --preview)")
    save(merge(load(sys.argv[1]), load(sys.argv[2])), sys.argv[3])


if __name__ == "__main__":
    if "--preview" in sys.argv:
        try:
            main()
        except (ValueError, OSError, RecursionError, OverflowError) as exc:
            sys.exit("未完成: " + str(exc))
    else:
        run(main)
