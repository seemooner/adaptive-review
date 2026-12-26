"""Import formal adaptive-ui snapshots (new or existing course) and bridge mobile text backups."""
import argparse
import json
import sys
from copy import deepcopy
from pathlib import Path
from mobile_backup import validate_backup
from validate_progress import check, ensure_utf8_stdio, load, pairs, run, save, validate

ALLOWED_FORMAL_ITEM_KEYS = frozenset("id text chapter points options multi topic_ids".split())
LOCKED_STATES = ("pending", "graded", "archived")


def _extract_snapshot(s):
    check(isinstance(s, dict), "快照格式无效")
    data = s.get("data")
    check(
        isinstance(data, dict)
        and s.get("format") == "adaptive-ui-1.2"
        and data.get("kind") in ("quiz-group", "answer-sheet"),
        "只接受正式卷",
    )
    items = data.get("items")
    check(
        isinstance(items, list)
        and items
        and s.get("order") == list(range(len(items)))
        and all(type(i) is int for i in s["order"])
        and type(s.get("current")) is int
        and s["current"] in s["order"],
        "题序无效",
    )
    check(
        all(isinstance(q, dict) and set(q) <= ALLOWED_FORMAL_ITEM_KEYS for q in items),
        "正式卷字段不符，检查答案键",
    )
    check(s.get("state") == ("pending" if s.get("receipt") else "draft"), "页面状态不一致")
    check(type(s.get("round")) is int and s["round"] >= 1, "轮次无效")
    check(isinstance(s.get("answers"), dict), "作答格式无效")
    check(isinstance(s.get("history", []), list), "历史格式无效")
    history = list(s.get("history", []))
    receipts = set()
    for number, entry in enumerate(history, 1):
        check(isinstance(entry, dict) and type(entry.get("round")) is int
              and entry["round"] == number, "轮次不连续")
        check(isinstance(entry.get("answers"), dict), "历史作答格式无效")
        receipt = entry.get("receipt")
        check(isinstance(receipt, dict) and isinstance(receipt.get("id"), str)
              and receipt["id"].strip() and isinstance(receipt.get("at"), str), "历史回执无效")
        check(receipt["id"] not in receipts, "历史回执重复")
        receipts.add(receipt["id"])
    if s.get("receipt"):
        check(
            history
            and history[-1]
            == dict(answers=s["answers"], round=s["round"], receipt=s["receipt"]),
            "提交与历史不一致",
        )
    else:
        history.append(dict(answers=s["answers"], round=s["round"], receipt=None))
    check(len(history) == s["round"], "轮次不连续")
    return data, items, history


def _build_attempts_for_history(items, history, *, schema_version="1.2"):
    out = []
    for h in history:
        receipt = h["receipt"]
        check(receipt or h is history[-1], "旧轮次缺少回执")
        check(set(h["answers"]) <= {"q" + str(i) for i in range(len(items))}, "未知作答")
        for i, q in enumerate(items):
            ans = h["answers"].get("q" + str(i), "")
            if isinstance(ans, list):
                check(
                    len(ans) == len(set(ans))
                    and set(ans) <= set(q["options"])
                    and (q["multi"] or len(ans) <= 1),
                    "选项不符",
                )
                ans = json.dumps(ans, ensure_ascii=False) if ans else ""
            elif q.get("options"):
                check(ans == "", "选项格式不符")
            a = dict(
                id=(receipt["id"] if receipt else "draft") + "-" + q["id"],
                round=h["round"],
                question_id=q["id"],
                status="pending" if receipt else "draft",
                original_answer=ans,
                hint_level=0,
                answer_revealed=False,
            )
            if schema_version == "1.3":
                a["eval_source"] = None
                a["grading_status"] = "ungraded"
                a["exposure_phase"] = "none"
            if receipt:
                a["submitted_at"] = receipt["at"]
            out.append(a)
    return out


def _build_quiz_and_topics(data, items, s, existing_topics=None):
    topics_out = []
    by_name = {t["name"]: t["id"] for t in (existing_topics or [])}
    used_ids = {t["id"] for t in (existing_topics or [])}

    def _alloc_topic_id():
        idx = 1
        while f"t{idx}" in used_ids:
            idx += 1
        tid = f"t{idx}"
        used_ids.add(tid)
        return tid

    questions = []
    for q in items:
        explicit = q.get("topic_ids")
        if explicit and existing_topics is not None and all(tid in used_ids for tid in explicit):
            q_topics = list(explicit)
        else:
            title = q["chapter"]
            if title not in by_name:
                tid = _alloc_topic_id()
                by_name[title] = tid
                topics_out.append(
                    dict(
                        id=tid,
                        unit_id=data["id"],
                        name=title,
                        mastery="untested",
                        exam_priority="medium",
                        evidence_attempt_ids=[],
                    )
                )
            q_topics = [by_name[title]]
        opts = q.get("options", {})
        questions.append(
            dict(
                id=q["id"],
                type=(
                    ("multiple_choice" if q["multi"] else "single_choice")
                    if opts
                    else "calculation"
                ),
                prompt=q["text"],
                points=q["points"],
                topic_ids=q_topics,
                options=[dict(id=k, text=v) for k, v in opts.items()],
                option_order=list(opts),
            )
        )

    quiz = dict(
        id=data["id"],
        revision=data["revision"],
        feedback_mode="formal",
        state=s["state"],
        current_round=s["round"],
        questions=questions,
        question_order=[items[i]["id"] for i in s["order"]],
        target_points=data["target"],
        public_rules=data["rules"],
    )
    if s.get("receipt"):
        quiz["submission_id"] = s["receipt"]["id"]
    return quiz, topics_out


def convert(s, course, session, *, schema_version="1.2"):
    check(schema_version in ("1.2", "1.3"), "不支持的档案版本")
    data, items, history = _extract_snapshot(s)
    d = load(Path(__file__).resolve().parents[1] / "assets/progress-template.json")
    if schema_version == "1.3":
        d["schema_version"] = "1.3"
        d["grading_revisions"] = []
    m = d["meta"]
    m.update(
        course=course,
        mode="calculation_drill" if data["kind"] == "answer-sheet" else "chapter_review",
        current_unit_id=data["id"],
    )
    total = sum(q["points"] for q in items)
    m["target_score_rate"] = data["target"] / total if total else None
    quiz, new_topics = _build_quiz_and_topics(data, items, s, existing_topics=[])
    d.update(
        topics=new_topics,
        session_id=session,
        next_action="review" if s.get("receipt") else "resume",
        cursor_question_id=items[s["current"]]["id"],
        quiz=quiz,
        attempts=_build_attempts_for_history(items, history, schema_version=schema_version),
    )
    return validate(d)


def plan_import_into_course(snapshot, existing_course_doc):
    """Preview importing a formal adaptive-ui snapshot into an existing 1.2 course doc."""
    base = deepcopy(validate(existing_course_doc))
    data, items, history = _extract_snapshot(snapshot)
    conflicts = []
    duplicates = []
    added = {"topics": [], "quizzes": [], "attempts": []}

    bound_course = data.get("course")
    bound_session = data.get("session_id")
    if bound_course is not None and bound_course != base["meta"]["course"]:
        conflicts.append(
            dict(
                code="course_mismatch",
                message="快照课程与目标档案不一致",
                existing=base["meta"]["course"],
                incoming=bound_course,
            )
        )
    if bound_session is not None and bound_session != base["session_id"]:
        conflicts.append(
            dict(
                code="session_mismatch",
                message="快照会话与目标档案不一致",
                existing=base["session_id"],
                incoming=bound_session,
            )
        )
    if conflicts:
        return {"added": added, "duplicates": duplicates, "conflicts": conflicts, "merged": None}

    incoming_quiz, new_topics = _build_quiz_and_topics(
        data, items, snapshot, existing_topics=base["topics"]
    )
    incoming_attempts = _build_attempts_for_history(
        items, history, schema_version=base["schema_version"]
    )

    all_quizzes = {q["id"]: q for q in base["quiz_history"]}
    if base.get("quiz"):
        all_quizzes[base["quiz"]["id"]] = base["quiz"]
    existing_quiz = all_quizzes.get(incoming_quiz["id"])

    if existing_quiz is not None:
        if (
            existing_quiz["revision"] != incoming_quiz["revision"]
            or existing_quiz["question_order"] != incoming_quiz["question_order"]
            or existing_quiz["questions"] != incoming_quiz["questions"]
            or existing_quiz["feedback_mode"] != incoming_quiz["feedback_mode"]
            or any(
                k in existing_quiz and existing_quiz[k] != incoming_quiz[k]
                for k in ("public_rules", "target_points")
            )
        ):
            conflicts.append(
                dict(
                    code="quiz_conflict",
                    message=f"同题组 {incoming_quiz['id']} 修订、题目或评分规则不一致",
                    existing=dict(revision=existing_quiz["revision"], question_order=existing_quiz["question_order"]),
                    incoming=dict(revision=incoming_quiz["revision"], question_order=incoming_quiz["question_order"]),
                )
            )
        inc_sid = incoming_quiz.get("submission_id")
        ex_sid = existing_quiz.get("submission_id")
        if (
            inc_sid
            and ex_sid
            and incoming_quiz["current_round"] == existing_quiz.get("current_round")
            and inc_sid != ex_sid
        ):
            conflicts.append(
                dict(
                    code="receipt_conflict",
                    message=f"题组 {incoming_quiz['id']} 第 {incoming_quiz['current_round']} 轮回执冲突",
                    existing=ex_sid,
                    incoming=inc_sid,
                )
            )
        if (
            existing_quiz.get("state") in LOCKED_STATES
            and incoming_quiz["state"] not in LOCKED_STATES
            and incoming_quiz["current_round"] <= existing_quiz.get("current_round", 1)
        ):
            conflicts.append(
                dict(
                    code="state_conflict",
                    message=f"不能用未提交草稿覆盖已锁定轮次 {existing_quiz.get('current_round')}",
                    existing=existing_quiz.get("state"),
                    incoming=incoming_quiz["state"],
                )
            )
    else:
        for other in all_quizzes.values():
            inc_sid = incoming_quiz.get("submission_id")
            if inc_sid and other.get("submission_id") == inc_sid:
                conflicts.append(
                    dict(
                        code="receipt_conflict",
                        message=f"回执 {inc_sid} 已被题组 {other['id']} 使用",
                        existing=other["id"],
                        incoming=incoming_quiz["id"],
                    )
                )
        active = base.get("quiz")
        if active is not None:
            active_state = active.get("state")
            has_draft = any(
                a["question_id"] in active["question_order"] and a["status"] == "draft"
                for a in base["attempts"]
            )
            if active_state in ("draft", "paused") or (active_state is None and has_draft):
                conflicts.append(
                    dict(
                        code="active_draft_exists",
                        message=f"当前题组 {active['id']} 仍有未交草稿，请先交卷或备份后再导入新卷",
                        existing=active["id"],
                        incoming=incoming_quiz["id"],
                    )
                )

    ex_by_key = {(a["question_id"], a["round"]): a for a in base["attempts"]}
    ex_by_id = {a["id"]: a for a in base["attempts"]}
    new_attempts = []
    for a in incoming_attempts:
        key = (a["question_id"], a["round"])
        ex = ex_by_key.get(key)
        ex_id = ex_by_id.get(a["id"])
        if ex is not None:
            same_locked = (
                ex.get("status") in ("pending", "submitted", "retested")
                and a["status"] == "pending"
                and ex["original_answer"] == a["original_answer"]
                and ex.get("submitted_at") == a.get("submitted_at")
            )
            if ex == a or same_locked:
                duplicates.append(dict(kind="attempt", question_id=a["question_id"], round=a["round"], id=ex["id"]))
                continue
            conflicts.append(
                dict(
                    code="answer_conflict",
                    message=f"作答记录冲突: {a['question_id']} 第 {a['round']} 轮",
                    existing=deepcopy(ex),
                    incoming=deepcopy(a),
                )
            )
        elif ex_id is not None:
            conflicts.append(
                dict(
                    code="attempt_id_conflict",
                    message=f"作答记录 ID 冲突: {a['id']}",
                    existing=deepcopy(ex_id),
                    incoming=deepcopy(a),
                )
            )
        else:
            new_attempts.append(a)

    if conflicts:
        return {"added": added, "duplicates": duplicates, "conflicts": conflicts, "merged": None}

    if new_topics:
        base["topics"].extend(new_topics)
        added["topics"] = [t["id"] for t in new_topics]
    if existing_quiz is None:
        if base.get("quiz") is not None:
            base["quiz_history"].append(base["quiz"])
        base["quiz"] = incoming_quiz
        added["quizzes"].append(incoming_quiz["id"])
    else:
        duplicates.append(dict(kind="quiz", id=incoming_quiz["id"]))
        if base.get("quiz") and base["quiz"]["id"] == incoming_quiz["id"]:
            cur_r = base["quiz"].get("current_round", 1)
            inc_r = incoming_quiz["current_round"]
            if inc_r > cur_r:
                base["quiz"]["current_round"] = inc_r
                base["quiz"]["state"] = incoming_quiz["state"]
                if incoming_quiz.get("submission_id"):
                    base["quiz"]["submission_id"] = incoming_quiz["submission_id"]
                else:
                    base["quiz"].pop("submission_id", None)
            elif (
                inc_r == cur_r
                and base["quiz"].get("state") not in LOCKED_STATES
                and incoming_quiz["state"] in LOCKED_STATES
            ):
                base["quiz"]["state"] = incoming_quiz["state"]
                base["quiz"]["submission_id"] = incoming_quiz["submission_id"]
    if new_attempts:
        base["attempts"].extend(new_attempts)
        added["attempts"] = [a["id"] for a in new_attempts]
    # A replay must not move a learner away from their current question.
    if (new_attempts or existing_quiz is None) and base.get("quiz") and base["quiz"]["id"] == incoming_quiz["id"]:
        base["cursor_question_id"] = items[snapshot["current"]]["id"]
        base["next_action"] = "review" if snapshot.get("receipt") else "resume"

    validated = validate(base)
    return {"added": added, "duplicates": duplicates, "conflicts": [], "merged": validated}


def import_into_course(snapshot, existing_course_doc):
    plan = plan_import_into_course(snapshot, existing_course_doc)
    if plan["conflicts"]:
        msgs = "; ".join(c["message"] for c in plan["conflicts"])
        raise ValueError(msgs)
    return plan["merged"]


def _parse_target_rate(target_str, total_points):
    if not target_str or not total_points:
        return None
    if isinstance(target_str, str) and "/" in target_str:
        num_s, den_s = target_str.split("/", 1)
        try:
            num, den = float(num_s.strip()), float(den_s.strip())
            if den > 0 and 0 <= num / den <= 1:
                return round(num / den, 6)
        except ValueError:
            return None
    if isinstance(target_str, str) and target_str.strip().endswith("%"):
        try:
            val = float(target_str.strip()[:-1]) / 100.0
            if 0 <= val <= 1:
                return round(val, 6)
        except ValueError:
            return None
    return None


def mobile_backup_to_progress(mobile_doc):
    """Validate the short receipt (1.2 or 1.3) before mapping it to a progress archive."""
    validate_backup(mobile_doc)
    is_1_3 = mobile_doc.get("format") == "adaptive-review-mobile-text-1.3"
    d = load(Path(__file__).resolve().parents[1] / "assets/progress-template.json")
    if is_1_3:
        d["schema_version"] = "1.3"
        d["grading_revisions"] = []
    total_points = sum(q["points"] for q in mobile_doc["questions"])
    rate = _parse_target_rate(mobile_doc.get("target"), total_points)
    d["session_id"] = mobile_doc["session_id"]
    d["meta"].update(
        course=mobile_doc["course"],
        strategy=mobile_doc.get("strategy") or "sprint",
        track="exam_review" if (mobile_doc.get("strategy") or "sprint") == "sprint" else "course_learning",
        mode=mobile_doc.get("mode") or "chapter_review",
        interaction_mode=mobile_doc.get("interaction_mode") or "quiz_group",
        feedback_mode=mobile_doc.get("feedback_mode") or "formal",
        target_score_rate=rate,
        current_unit_id=mobile_doc["quiz_id"],
    )
    topic_id = "t1"
    d["topics"] = [
        dict(
            id=topic_id,
            unit_id=mobile_doc["quiz_id"],
            name=mobile_doc["course"],
            mastery="untested",
            exam_priority="medium",
            evidence_attempt_ids=[],
        )
    ]
    quiz_questions = []
    for q in mobile_doc["questions"]:
        opts = q.get("options") or {}
        opt_order = list(q.get("option_order") or [])
        quiz_questions.append(
            dict(
                id=q["id"],
                type=q["type"],
                prompt=q["prompt"],
                points=q["points"],
                topic_ids=[topic_id],
                options=[dict(id=k, text=opts[k]) for k in opt_order],
                option_order=opt_order,
            )
        )
    quiz = dict(
        id=mobile_doc["quiz_id"],
        revision=mobile_doc["quiz_revision"],
        feedback_mode=d["meta"]["feedback_mode"],
        state=mobile_doc["state"],
        current_round=mobile_doc["round"],
        question_order=list(mobile_doc["question_order"]),
        questions=quiz_questions,
    )
    if mobile_doc.get("public_rules"):
        quiz["public_rules"] = mobile_doc["public_rules"]
    if mobile_doc.get("submission_id"):
        quiz["submission_id"] = mobile_doc["submission_id"]
    d["quiz"] = quiz
    d["cursor_question_id"] = mobile_doc.get("cursor_question_id")
    d["next_action"] = mobile_doc["next_action"]
    d["unfinished_tasks"] = list(mobile_doc.get("unfinished_tasks") or [])
    d["quick_notes"] = list(mobile_doc.get("quick_notes") or [])

    attempts = []
    has_graded_1_3 = False
    for h in mobile_doc.get("history") or []:
        sid = h["submission_id"]
        statuses = h.get("statuses") or {}
        scores = h.get("scores") or {}
        max_scores = h.get("max_scores") or {}
        bases = h.get("grading_bases") or {}
        hints = h.get("hint_levels") or {}
        reveals = h.get("answer_revealed") or {}
        eval_sources = h.get("eval_sources") or {}
        grading_statuses = h.get("grading_statuses") or {}
        exposure_phases = h.get("exposure_phases") or {}
        effective_status = {
            qid: statuses.get(qid, "submitted" if qid in scores else "pending")
            for qid in h["answers"]
        }
        graded = {qid for qid, status in effective_status.items() if status in ("submitted", "retested")}
        check(graded == scores.keys() == max_scores.keys() == bases.keys(),
              f"第 {h['round']} 轮历史评分与状态不一致")
        check(h.get("state") not in ("graded", "archived") or graded == h["answers"].keys(),
              f"第 {h['round']} 轮历史评分不完整")
        for qid, ans in h["answers"].items():
            st = effective_status[qid]
            rev = reveals.get(qid, False)
            a = dict(
                id=f"{sid}-{qid}",
                question_id=qid,
                round=h["round"],
                status=st,
                original_answer=ans,
                hint_level=hints.get(qid, 0),
                answer_revealed=rev,
                submitted_at=h["submitted_at"],
            )
            if is_1_3:
                a["exposure_phase"] = exposure_phases.get(qid) or ("unknown" if rev else "none")
            if st in ("submitted", "retested"):
                a["score"] = scores[qid]
                a["max_score"] = max_scores[qid]
                a["grading_basis"] = bases[qid]
                if is_1_3:
                    a["eval_source"] = eval_sources.get(qid) or "legacy_unknown"
                    a["grading_status"] = grading_statuses.get(qid) or "provisional"
                    has_graded_1_3 = True
            elif is_1_3:
                a["eval_source"] = None
                a["grading_status"] = "ungraded"
            attempts.append(a)

    active_sid = mobile_doc.get("submission_id")
    for q in mobile_doc["questions"]:
        qid = q["id"]
        rev = q.get("answer_revealed", False)
        if mobile_doc["state"] in ("draft", "paused"):
            a = dict(
                id=f"draft-r{mobile_doc['round']}-{qid}",
                question_id=qid,
                round=mobile_doc["round"],
                status="draft",
                original_answer=q.get("answer", ""),
                hint_level=q.get("hint_level", 0),
                answer_revealed=rev,
            )
            if is_1_3:
                a["eval_source"] = None
                a["grading_status"] = "ungraded"
                a["exposure_phase"] = q.get("exposure_phase") or ("unknown" if rev else "none")
        elif mobile_doc["state"] == "pending":
            a = dict(
                id=f"{active_sid}-{qid}",
                question_id=qid,
                round=mobile_doc["round"],
                status="pending",
                original_answer=q.get("answer", ""),
                hint_level=q.get("hint_level", 0),
                answer_revealed=rev,
                submitted_at=mobile_doc["submitted_at"],
            )
            if is_1_3:
                a["eval_source"] = None
                a["grading_status"] = "ungraded"
                a["exposure_phase"] = q.get("exposure_phase") or ("unknown" if rev else "none")
        else:
            a = dict(
                id=f"{active_sid}-{qid}",
                question_id=qid,
                round=mobile_doc["round"],
                status=q["status"],
                original_answer=q.get("answer", ""),
                hint_level=q.get("hint_level", 0),
                answer_revealed=rev,
                submitted_at=mobile_doc["submitted_at"],
                score=q["score"],
                max_score=q["max_score"],
                grading_basis=q["grading_basis"],
            )
            if is_1_3:
                a["eval_source"] = q.get("eval_source") or "legacy_unknown"
                a["grading_status"] = q.get("grading_status") or "provisional"
                a["exposure_phase"] = q.get("exposure_phase") or ("unknown" if rev else "none")
                has_graded_1_3 = True
            if q.get("error_types"):
                a["error_types"] = list(q["error_types"])
            if q.get("feedback") is not None:
                a["feedback"] = q["feedback"]
        attempts.append(a)
    d["attempts"] = attempts
    if is_1_3 and has_graded_1_3:
        d.setdefault("legacy_notes", []).append(
            "来自短行回执 1.3 摘要，完整评分细则与修订链请以完整档案为准。"
        )
    return validate(d)


def _read_snapshot_file(path_str):
    p = Path(path_str)
    check(p.stat().st_size <= 16 * 1024 * 1024, "文件过大")
    return json.loads(p.read_text("utf-8-sig"), object_pairs_hook=pairs)


def main():
    ensure_utf8_stdio()
    if "--into" in sys.argv:
        parser = argparse.ArgumentParser(description="Import formal snapshot into existing course JSON")
        parser.add_argument("snapshot")
        parser.add_argument("output", nargs="?")
        parser.add_argument("--into", required=True)
        parser.add_argument("--preview", action="store_true")
        parser.add_argument("--unassisted", action="store_true")
        args = parser.parse_args()
        check(args.unassisted, "导入正式网页卷须传 --unassisted 声明未受助且未泄题")
        snap = _read_snapshot_file(args.snapshot)
        existing = load(args.into)
        plan = plan_import_into_course(snap, existing)
        summary = {k: plan[k] for k in ("added", "duplicates", "conflicts")}
        if args.preview:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return
        check(not plan["conflicts"], "存在冲突，已暂停写入: " + "; ".join(c["message"] for c in plan["conflicts"]))
        check(bool(args.output), "请指定输出新文件路径，或传 --preview")
        save(plan["merged"], args.output)
        return

    parser = argparse.ArgumentParser(description="Convert formal snapshot to Adaptive Review progress JSON")
    parser.add_argument("snapshot")
    parser.add_argument("output")
    parser.add_argument("course")
    parser.add_argument("session")
    parser.add_argument("--unassisted", action="store_true")
    parser.add_argument("--schema", choices=("1.2", "1.3"), default="1.2")
    args = parser.parse_args()
    check(args.unassisted, "导入正式网页卷须传 --unassisted 声明未受助且未泄题")
    save(
        convert(_read_snapshot_file(args.snapshot), args.course, args.session, schema_version=args.schema),
        args.output,
    )


if __name__ == "__main__":
    if "--preview" in sys.argv:
        try:
            main()
        except (ValueError, OSError, RecursionError, OverflowError) as exc:
            sys.exit("未完成: " + str(exc))
    else:
        run(main)
