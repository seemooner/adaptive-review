"""Append-only local subjective review dossier and compatible Schema 1.3 snapshots."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from evidence import (
    collect_exposure_map, evaluate_topic_evidence, parse_iso_datetime,
    recompute_topic_state, resolve_grading_revisions,
)
from export_progress import blind_payload, scan_review_text, _format_findings
from subjective_review import evaluate, fields, label, text, validate_rubric
from validate_progress import check, pairs, run, save, validate

FORMAT = "adaptive-review-subjective-1.0"


def _indexes(progress, rubrics):
    check(progress["schema_version"] == "1.3", "请先把 1.2 原档迁移到独立的 1.3 副本")
    quizzes = progress["quiz_history"] + ([progress["quiz"]] if progress.get("quiz") else [])
    owners = {q["id"]: quiz for quiz in quizzes for q in quiz["questions"]}
    questions = {q["id"]: q for quiz in quizzes for q in quiz["questions"]}
    attempts = {a["id"]: a for a in progress["attempts"]}
    check(isinstance(rubrics, list) and rubrics, "需提供冻结细则数组")
    rules = {}
    for rubric in rubrics:
        check(isinstance(rubric, dict) and text(rubric.get("question_id")), "缺少细则题号")
        qid = rubric["question_id"]
        check(qid in owners and qid not in rules, "题号未知或细则重复")
        order = validate_rubric(rubric, owners[qid], questions[qid])
        rules[qid] = (rubric, order)
    return owners, questions, attempts, rules


def create_book(progress, rubrics):
    _indexes(validate(progress), rubrics)
    return dict(format=FORMAT, base=deepcopy(progress), rubrics=deepcopy(rubrics),
                frozen_sha256=_digest([progress, rubrics]), entries=[])


def _time(value):
    check(text(value), "复核时间无效")
    try:
        return parse_iso_datetime(value)
    except ValueError:
        raise ValueError("请使用带时区的 ISO 8601 复核时间") from None


def _check_request(req, history, attempt):
    fields(req, ("review_id", "previous", "attempt_id", "action", "reviewer", "session", "kind",
                 "recorded_at", "reason"), ("findings", "independent", "borderline", "blind_ids"))
    check(all(label(req[k]) for k in ("review_id", "reviewer", "session")) and text(req["reason"]),
          "复核标识或理由无效")
    check(req["kind"] in ("model", "human") and text(req["recorded_at"]), "复核来源或时间无效")
    check(all(type(req.get(k, False)) is bool for k in ("independent", "borderline", "blind_ids")), "复核标记须为布尔值")
    check(req["previous"] == (history[-1]["request"]["review_id"] if history else None),
          "前序复核不匹配，请保留两份档案并核对分支")
    when = _time(req["recorded_at"])
    previous_time = history[-1]["request"]["recorded_at"] if history else attempt["submitted_at"]
    check(when.tzinfo and when >= parse_iso_datetime(previous_time), "复核时间早于作答或前序复核")
    action = req["action"]
    check(action in ("initial", "review", "appeal", "resolve"), "复核动作无效")
    if not history:
        check(action == "initial" or (action == "appeal" and attempt.get("score") is not None),
              "首次须逐点初评，已有成绩也可直接申诉")
    else:
        check(action != "initial", "已有初评，须追加复核")
        if action == "review":
            check(any(e["request"]["action"] in ("initial", "resolve") for e in history),
                  "旧成绩申诉无逐点初评，须独立人工裁决")
    check(("findings" in req) == (action != "appeal"), "申诉不打分，其他操作须逐点说明")
    check(action != "initial" or req["kind"] == "model", "初评为模型暂评，人工意见请追加独立复核")
    check(not req.get("independent") or action in ("review", "resolve"), "本动作不能声明独立复核")


def _decide(req, history, attempt, rubric, order):
    _check_request(req, history, attempt)
    action = req["action"]
    if action == "appeal":
        return dict(score=attempt["score"], grading_status="disputed", eval_source=attempt["eval_source"],
                    flags=["appeal"], points=[], candidate_score=None, independent=False)
    findings = req["findings"]
    if req.get("blind_ids"):
        check(action in ("review", "resolve") and isinstance(findings, list), "盲评须逐点复核")
        aliases = {f"P{i}": p["point_id"] for i, p in enumerate(rubric["points"], 1)}
        findings = deepcopy(findings)
        for row in findings:
            check(isinstance(row, dict) and text(row.get("point_id")) and row["point_id"] in aliases,
                  "未知盲评采分点")
            row["point_id"] = aliases[row["point_id"]]
    decision = evaluate(attempt["original_answer"], rubric["points"], order, findings)
    flags = set(decision["flags"])
    candidate = decision["score"]
    independent = req.get("independent", False) and all(
        req["reviewer"].casefold() != e["request"]["reviewer"].casefold()
        and req["session"].casefold() != e["request"]["session"].casefold()
        for e in history
    )
    if req.get("borderline") or candidate == attempt["max_score"]:
        flags.add("promotion_check")
    trusted = "human_verified" if req["kind"] == "human" else "model_audited"
    status, source = "provisional", "model_single"
    score = candidate
    prior_status = attempt["grading_status"]
    if action == "resolve":
        check(independent and req["kind"] == "human" and prior_status in ("disputed", "provisional"),
              "须由独立人工复核未决记录")
        check(not flags.intersection(("uncertain", "context_required", "semantic_conflict")),
              "语义未决，不能完成裁决")
        status, source = "verified", trusted
    elif action == "initial":
        flags.add("independent_review_required")
        if prior_status == "disputed" or (prior_status == "verified" and candidate != attempt["score"]):
            status, source, score = "disputed", attempt["eval_source"], attempt["score"]
            flags.add("prior_conflict")
        elif prior_status == "verified":
            # A matching tentative check cannot displace an existing verified mark.
            status, source = prior_status, attempt["eval_source"]
    else:
        if not independent:
            flags.add("self_check")
        baseline = next(e["result"] for e in reversed(history)
                        if e["request"]["action"] in ("initial", "resolve"))
        changed = {a["point_id"] for a, b in zip(baseline["points"], decision["points"])
                   if "unclear" not in (a["semantic"], b["semantic"])
                   and a["hit"] != b["hit"]}
        if "uncertain" in baseline["flags"]:
            flags.add("uncertain")
        if changed:
            flags.add("point_conflict")
            if any(p["point_id"] in changed and p.get("critical") for p in rubric["points"]):
                flags.add("critical_conflict")
        if prior_status == "disputed" or changed or "semantic_conflict" in flags:
            status, source, score = "disputed", attempt["eval_source"], attempt["score"]
        elif prior_status == "verified":
            status, source, score = prior_status, attempt["eval_source"], attempt["score"]
        elif independent and not flags.intersection(("uncertain", "context_required")):
            status, source = "verified", trusted
        else:
            score, source = attempt["score"], attempt["eval_source"]
    if "semantic_conflict" in flags and status != "disputed":
        status = "disputed"
    decision.update(score=score, candidate_score=candidate, grading_status=status,
                    eval_source=source, independent=independent, flags=sorted(flags))
    return decision


def _snapshot_revision(a, rid, parent, version, at, reason):
    return dict(revision_id=rid, attempt_id=a["id"], supersedes=parent,
                rubric_version=version, recorded_at=at, reason=reason,
                **{k: a[k] for k in ("score", "max_score", "grading_basis", "eval_source", "grading_status")})


def _canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False)


def _digest(data):
    # Detect accidental edits across copies. This does not authenticate reviewers.
    return hashlib.sha256(_canonical(data).encode("utf8")).hexdigest()


def _replay(book, new=None):
    fields(book, ("format", "base", "rubrics", "entries", "frozen_sha256"))
    check(book["frozen_sha256"] == _digest([book["base"], book["rubrics"]]), "原档或冻结细则已改变")
    parent_digest = book["frozen_sha256"]
    check(book["format"] == FORMAT and isinstance(book["entries"], list), "复核档案格式不符")
    progress = deepcopy(validate(book["base"]))
    owners, questions, attempts, rules = _indexes(progress, book["rubrics"])
    revisions = progress.setdefault("grading_revisions", [])
    active = resolve_grading_revisions(revisions, attempts, questions)["active_by_attempt"]
    seen, histories = {}, {}
    entries = list(book["entries"])
    if new is not None:
        entries.append({"request": new})
    for entry in entries:
        fresh = new is not None and entry is entries[-1]
        fields(entry, ("request",) if fresh else ("request", "result", "sha256"))
        req = entry["request"]
        check(isinstance(req, dict) and label(req.get("review_id")) and text(req.get("attempt_id")),
              "复核输入缺少标识")
        rid, aid = req["review_id"], req["attempt_id"]
        if rid in seen:
            check(fresh and _canonical(req) == _canonical(seen[rid]), "复核 ID 重复或内容冲突")
            entries.pop()
            break
        seen[rid] = req
        a = attempts.get(aid)
        check(a is not None and a["status"] != "draft" and not a.get("invalidated"),
              "仅可复核有效的已交作答")
        qid = a["question_id"]
        check(qid in rules and owners[qid].get("state") not in ("draft", "paused"), "作答未锁定或缺少冻结细则")
        rubric, order = rules[qid]
        version = rubric["rubric_version"]
        prior = active.get(aid)
        if prior is None and a["status"] != "pending":
            prior = _snapshot_revision(a, "original-" + rid, None, version, a["submitted_at"], "保留复核前评分")
            revisions.append(prior)
        if prior:
            check(_time(req.get("recorded_at")) >= parse_iso_datetime(prior["recorded_at"]),
                  "复核早于已有修订")
        if a["status"] == "pending":
            a.update(status="submitted" if a["round"] == 1 else "retested",
                     grading_basis="simulated_rubric", max_score=questions[qid]["points"])
        history = histories.setdefault(aid, [])
        decision = _decide(req, history, a, rubric, order)
        parent_digest = _digest([parent_digest, req, decision])
        if fresh:
            entry.update(result=decision, sha256=parent_digest)
        else:
            check(entry["sha256"] == parent_digest, "复核记录或历史顺序已改变")
            check(_canonical(decision) == _canonical(entry["result"]), "复核记录与逐点重算不符")
        history.append(entry)
        a.update({k: decision[k] for k in ("score", "grading_status", "eval_source")})
        revision = _snapshot_revision(a, "review-" + rid, prior["revision_id"] if prior else None,
                                      version, req["recorded_at"], "subjective/" + req["action"] + "/" + rid)
        revisions.append(revision)
        active[aid] = revision

    # Never auto-promote. Recompute only affected evidence and cap stale mastery.
    exposed = collect_exposure_map(attempts.values(), schema_version="1.3")
    for topic in progress["topics"]:
        touched = [aid for aid in histories if topic["id"] in questions[attempts[aid]["question_id"]]["topic_ids"]]
        if not touched:
            continue
        ids = topic.setdefault("evidence_attempt_ids", [])
        for aid in touched:
            a = attempts[aid]
            if a["grading_status"] == "disputed" and aid in ids:
                ids.remove(aid)
            if a["grading_status"] == "verified" and a["score"] == a["max_score"] and aid not in ids:
                ids.append(aid)
        recompute_topic_state(topic, attempts, questions, exposed, revisions=revisions,
                              schema_version="1.3", allow_downgrade=True)
    remaining = False
    for quiz in progress["quiz_history"] + ([progress["quiz"]] if progress.get("quiz") else []):
        if quiz.get("state") == "pending":
            records = [a for a in attempts.values() if a["question_id"] in quiz["question_order"]
                       and a["round"] == quiz["current_round"]]
            if all(a["status"] != "pending" for a in records):
                quiz["state"] = "graded"
            elif any(a["status"] != "pending" for a in records):
                remaining = True
    # A partially graded formal round has no valid 1.3 snapshot yet.
    resolve_grading_revisions(revisions, attempts, questions)
    return entries, None if remaining else validate(progress)


def append_review(book, request):
    check(isinstance(request, dict), "复核记录须为对象")
    entries, _ = _replay(book, request)
    return deepcopy(dict(book, entries=entries))


def snapshot(book):
    _, progress = _replay(book)
    check(progress is not None, "本轮还有待评题，请完成后再输出完整档案")
    return progress


def blind(book, aid, redactions, *, reviewed=False):
    _replay(book)
    owners, questions, attempts, rules = _indexes(book["base"], book["rubrics"])
    a = attempts.get(aid)
    check(a and a["status"] != "draft" and not a.get("invalidated"), "不得导出草稿或无效作答")
    qid = a["question_id"]
    check(qid in rules and owners[qid].get("state") not in ("draft", "paused"), "未锁定或缺少细则")
    return blind_payload(questions[qid], a["original_answer"], rules[qid][0]["points"],
                         redactions, reviewed=reviewed)


def eligibility(book, aid):
    """Position-only report for one answer, without quoting private text."""
    progress = snapshot(book)
    _, questions, attempts, _ = _indexes(progress, book["rubrics"])
    check(aid in attempts, "作答不存在")
    a = attempts[aid]
    exposed = collect_exposure_map(attempts.values(), schema_version="1.3")
    topics = []
    for index, topic in enumerate(progress["topics"]):
        if topic["id"] not in questions[a["question_id"]]["topic_ids"]:
            continue
        ev = evaluate_topic_evidence(topic, attempts, questions, exposed,
                                     revisions=progress["grading_revisions"], schema_version="1.3")
        topics.append(dict(index=index, mastery=topic["mastery"], paused=ev["has_disputed"],
                           verified_success=any(item[3] == aid for item in ev["verified_good"]),
                           delayed_success=any(item[3] == aid for item in ev["verified_delayed"])))
    return dict(grading_status=a["grading_status"], eval_source=a.get("eval_source"), topics=topics,
                reviews=[dict(index=i, flags=e["result"]["flags"]) for i, e in enumerate(book["entries"])
                         if e["request"]["attempt_id"] == aid])


def _read(path):
    check(Path(path).stat().st_size <= 64 * 1024 * 1024, "文件过大，请按课程拆分")
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=pairs,
                      parse_constant=lambda _: check(False, "非法数字"))


def _write(path, obj):
    body = json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2)
    check(len(body.encode("utf8")) < 64 * 1024 * 1024, "结果超过可读上限")
    with open(path, "x", encoding="utf8", newline="\n") as stream:
        stream.write(body + "\n")


def main():
    parser = argparse.ArgumentParser(description="离线主观题复核，所有输出必须使用新路径")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("init", "append", "scan", "blind", "snapshot", "status"):
        cli = sub.add_parser(cmd)
        cli.add_argument("source")
        if cmd in ("init", "append"):
            cli.add_argument("input", help="冻结细则数组或单次复核记录")
        if cmd in ("blind", "status"):
            cli.add_argument("attempt_id")
        if cmd == "blind":
            cli.add_argument("--redactions", help="仅在本地读取的附加遮盖词 JSON 数组")
        if cmd in ("blind", "snapshot"):
            cli.add_argument("--reviewed", action="store_true")
        if cmd not in ("scan", "status"):
            cli.add_argument("output")
    args = parser.parse_args()
    book = _read(args.source)
    if args.command == "init":
        book = create_book(book, _read(args.input))
    elif args.command == "status":
        print(json.dumps(eligibility(book, args.attempt_id), ensure_ascii=False, indent=2))
        return
    elif args.command == "append":
        book = append_review(book, _read(args.input))
    else:
        _replay(book)
        print(_format_findings(scan_review_text(book)))
        if args.command == "scan":
            return
        check(args.reviewed, "请人工核对后再传 --reviewed")
        if args.command == "snapshot":
            save(snapshot(book), args.output)
            return
        tokens = _read(args.redactions) if args.redactions else []
        _write(args.output, blind(book, args.attempt_id, tokens, reviewed=True))
        return
    _write(args.output, book)


if __name__ == "__main__":
    try:
        run(main)
    except (TypeError, KeyError, AttributeError):
        raise SystemExit("未完成: 输入字段类型或结构无效") from None
