"""Plain-text short-line segmented mobile backup protocol (1.2 default, 1.3 supported)."""
import argparse
import copy
import math
import re
import sys
from pathlib import Path

from evidence import check_grading_flags

FORMAT = "adaptive-review-mobile-text-1.2"
FORMAT_1_3 = "adaptive-review-mobile-text-1.3"
SUPPORTED_FORMATS = (FORMAT, FORMAT_1_3)
STORAGE_SCOPES = ("chat_only", "page_memory", "text_or_file_copy", "verified_persistent")
STATES = ("draft", "paused", "pending", "graded", "archived")
LOCKED_STATES = ("pending", "graded", "archived")
GRADED_STATES = ("graded", "archived")
STATE_RANK = {"draft": 0, "paused": 0, "pending": 1, "graded": 2, "archived": 3}
NEXT_ACTIONS = ("resume", "review", "learn", "summary", "pause")
QUESTION_TYPES = (
    "single_choice",
    "multiple_choice",
    "true_false",
    "fill_blank",
    "short_answer",
    "essay",
    "calculation",
    "flashcard",
)
GRADING_BASES = ("official_rubric", "simulated_rubric")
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
GRADED_GRADING_STATUSES = (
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
FORBIDDEN_1_3_HEAVY_KEYS = (
    "rubric",
    "rubric_items",
    "quote",
    "evidence_quotes",
    "grading_revisions",
)
FORBIDDEN_DRAFT_KEYS = (
    "reference_answer",
    "answer_key",
    "key",
    "score",
    "max_score",
    "grading_basis",
    "feedback",
    "error_types",
)
START_MARKER = "=== ADAPTIVE-REVIEW-BACKUP ==="
END_RE = re.compile(r"^=== END-PART (\d+)/(\d+) ===$")
PART_RE = re.compile(r"^(\d+)/(\d+)$")
Q_HEADER_RE = re.compile(r"^\[Q:([^\[\]\r\n]+)\]$")
HIST_HEADER_RE = re.compile(
    r"^\[HISTORY round=(\d+) submission_id=(\S+) submitted_at=(\S+)\]$"
)
ENVELOPE_KEYS = (
    "format",
    "storage_scope",
    "course",
    "session_id",
    "quiz_id",
    "quiz_revision",
    "round",
    "state",
)
META_KEYS = (
    "strategy",
    "mode",
    "interaction_mode",
    "feedback_mode",
    "target",
    "cursor_question_id",
    "next_action",
    "public_rules",
    "question_order",
    "submission_id",
    "submitted_at",
    "unfinished_tasks",
    "quick_notes",
)
LIST_META_KEYS = ("unfinished_tasks", "quick_notes")
Q_ALLOWED_KEYS = {
    "type",
    "points",
    "prompt",
    "option_order",
    "answer",
    "hint_level",
    "answer_revealed",
    "status",
    "score",
    "max_score",
    "grading_basis",
    "error_types",
    "feedback",
}
Q_1_3_ONLY_KEYS = {"eval_source", "grading_status", "exposure_phase"}
Q_ALLOWED_KEYS_1_3 = Q_ALLOWED_KEYS | Q_1_3_ONLY_KEYS


class BackupConflictError(ValueError):
    """Raised when a mobile backup fails validation or conflicts with existing state."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _is_num(val) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _fmt_num(val) -> str:
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val)


def _parse_num(raw: str, label: str) -> float | int:
    try:
        num = float(raw)
    except ValueError as exc:
        raise BackupConflictError("invalid_format", f"Invalid number for {label}: {raw!r}") from exc
    if not math.isfinite(num):
        raise BackupConflictError("invalid_format", f"Non-finite number for {label}: {raw!r}")
    return int(num) if num.is_integer() and "." not in raw else num


def _parse_pos_int(raw: str, label: str) -> int:
    if not raw.isdigit() or int(raw) < 1:
        raise BackupConflictError("invalid_format", f"Expected positive integer for {label}: {raw!r}")
    return int(raw)


def _parse_bool(raw: str, label: str) -> bool:
    if raw == "true":
        return True
    if raw == "false":
        return False
    raise BackupConflictError("invalid_format", f"Expected true/false for {label}: {raw!r}")


def _encode_field(key: str, value: str) -> list[str]:
    if not isinstance(value, str):
        raise BackupConflictError("invalid_format", f"Expected string for {key}")
    if "\n" in value or "\r" in value or value.startswith("|"):
        norm = value.replace("\r\n", "\n").replace("\r", "\n")
        lines = [f"{key}:"]
        for ln in norm.split("\n"):
            lines.append("  |" if ln == "" else f"  | {ln}")
        return lines
    return [f"{key}: {value}"] if value != "" else [f"{key}:"]


def _encode_list(key: str, items: list[str]) -> list[str]:
    lines = [f"{key}:"]
    for item in items:
        if not isinstance(item, str) or "\n" in item or "\r" in item:
            raise BackupConflictError("invalid_format", f"Invalid list item in {key}")
        lines.append("  |" if item == "" else f"  | {item}")
    return lines


def _doc_has_1_3_fields(doc: dict) -> bool:
    for q in doc.get("questions") or []:
        if any(k in q and q[k] is not None for k in Q_1_3_ONLY_KEYS):
            return True
    for h in doc.get("history") or []:
        if any(h.get(k) for k in ("eval_sources", "grading_statuses", "exposure_phases")):
            return True
    return False


def _check_flags(source, status, revealed, phase):
    try:
        check_grading_flags(source, status, revealed, phase)
    except ValueError as exc:
        raise BackupConflictError("invalid_format", str(exc)) from exc


def _validate_question(q: dict, state: str, *, fmt: str = FORMAT) -> None:
    if not isinstance(q, dict):
        raise BackupConflictError("invalid_format", "Question entry must be a dict")
    qid = q.get("id")
    if not isinstance(qid, str) or not qid.strip():
        raise BackupConflictError("invalid_format", "Question id must be non-empty string")
    for heavy in FORBIDDEN_1_3_HEAVY_KEYS:
        if heavy in q:
            raise BackupConflictError("invalid_format", f"Heavy detail field '{heavy}' is forbidden in short-line backup")
    if fmt == FORMAT:
        for k13 in Q_1_3_ONLY_KEYS:
            if k13 in q and q[k13] is not None:
                raise BackupConflictError("invalid_format", f"Field '{k13}' requires {FORMAT_1_3}")
    if state in ("draft", "paused", "pending"):
        for forbidden in FORBIDDEN_DRAFT_KEYS:
            if forbidden in q and q[forbidden] is not None:
                raise BackupConflictError(
                    "draft_leak",
                    f"Question {qid} contains forbidden field '{forbidden}' in state '{state}'",
                )
        if fmt == FORMAT_1_3:
            if q.get("eval_source") is not None:
                raise BackupConflictError(
                    "draft_leak",
                    f"Question {qid} cannot carry eval_source in state '{state}'",
                )
            gs = q.get("grading_status")
            if gs is not None and gs != "ungraded":
                raise BackupConflictError(
                    "draft_leak",
                    f"Question {qid} cannot carry grading_status '{gs}' in state '{state}'",
                )
    qtype = q.get("type")
    if qtype not in QUESTION_TYPES:
        raise BackupConflictError("invalid_format", f"Invalid question type for {qid}: {qtype!r}")
    pts = q.get("points")
    if not _is_num(pts) or pts < 0:
        raise BackupConflictError("invalid_format", f"Invalid points for {qid}: {pts!r}")
    if not isinstance(q.get("prompt"), str):
        raise BackupConflictError("invalid_format", f"Prompt must be string for {qid}")
    opts = q.get("options")
    opt_order = q.get("option_order")
    if qtype in ("single_choice", "multiple_choice"):
        if not isinstance(opts, dict) or len(opts) < 2:
            raise BackupConflictError("invalid_format", f"Question {qid} requires >= 2 options")
        if not isinstance(opt_order, list) or sorted(opt_order) != sorted(opts.keys()):
            raise BackupConflictError("invalid_format", f"option_order mismatch for {qid}")
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in opts.items()):
            raise BackupConflictError("invalid_format", f"Invalid option key/text for {qid}")
    elif opts is not None or opt_order is not None:
        opts = opts or {}
        opt_order = opt_order or []
        if not isinstance(opts, dict) or not isinstance(opt_order, list) or sorted(opt_order) != sorted(opts.keys()):
            raise BackupConflictError("invalid_format", f"option_order mismatch for {qid}")
    if not isinstance(q.get("answer", ""), str):
        raise BackupConflictError("invalid_format", f"Original answer must be string for {qid}")
    hl = q.get("hint_level", 0)
    if not isinstance(hl, int) or isinstance(hl, bool) or not (0 <= hl <= 4):
        raise BackupConflictError("invalid_format", f"Invalid hint_level for {qid}: {hl!r}")
    rev = q.get("answer_revealed", False)
    if not isinstance(rev, bool):
        raise BackupConflictError("invalid_format", f"Invalid answer_revealed for {qid}: {rev!r}")
    if fmt == FORMAT and (hl == 4) != rev:
        raise BackupConflictError("invalid_format", f"hint_level/answer_revealed mismatch for {qid}")
    if fmt == FORMAT_1_3:
        _check_flags(q.get("eval_source"), q.get("grading_status"), rev, q.get("exposure_phase"))
    if fmt == FORMAT_1_3 and "exposure_phase" in q and q["exposure_phase"] is not None:
        if q["exposure_phase"] not in EXPOSURE_PHASES:
            raise BackupConflictError("invalid_format", f"Invalid exposure_phase for {qid}: {q['exposure_phase']!r}")
    if state in GRADED_STATES:
        status = q.get("status")
        if status not in ("submitted", "retested"):
            raise BackupConflictError("invalid_format", f"Invalid graded status for {qid}: {status!r}")
        score = q.get("score")
        max_score = q.get("max_score")
        if not _is_num(max_score) or max_score != pts:
            raise BackupConflictError("invalid_format", f"max_score mismatch for {qid}")
        if not _is_num(score) or not (0 <= score <= max_score):
            raise BackupConflictError("invalid_format", f"Score out of range for {qid}: {score!r}")
        basis = q.get("grading_basis")
        if basis not in GRADING_BASES:
            raise BackupConflictError("invalid_format", f"Invalid grading_basis for {qid}: {basis!r}")
        if fmt == FORMAT_1_3:
            es = q.get("eval_source")
            if es is not None and es not in EVAL_SOURCES:
                raise BackupConflictError("invalid_format", f"Invalid eval_source for {qid}: {es!r}")
            gs = q.get("grading_status")
            if gs is not None and gs not in GRADED_GRADING_STATUSES:
                raise BackupConflictError("invalid_format", f"Invalid grading_status for {qid}: {gs!r}")
        if "error_types" in q and q["error_types"] is not None:
            if not isinstance(q["error_types"], list) or not all(isinstance(x, str) for x in q["error_types"]):
                raise BackupConflictError("invalid_format", f"Invalid error_types for {qid}")
        if "feedback" in q and q["feedback"] is not None and not isinstance(q["feedback"], str):
            raise BackupConflictError("invalid_format", f"Invalid feedback for {qid}")


def validate_backup(doc: dict) -> None:
    """Check the 1.2 mobile document before serialization or conversion."""
    _validate_doc(doc)


def _validate_doc(doc: dict) -> None:
    if not isinstance(doc, dict):
        raise BackupConflictError("invalid_format", "Backup payload must be a dict")
    fmt = doc.get("format", FORMAT)
    if fmt not in SUPPORTED_FORMATS:
        raise BackupConflictError("invalid_format", f"Unsupported format: {fmt!r}")
    scope = doc.get("storage_scope")
    if scope not in STORAGE_SCOPES:
        raise BackupConflictError("invalid_format", f"Invalid storage_scope: {scope!r}")
    for field in ("course", "session_id", "quiz_id"):
        val = doc.get(field)
        if not isinstance(val, str) or not val.strip():
            raise BackupConflictError("invalid_format", f"Missing required field: {field}")
    for field in ("quiz_revision", "round"):
        val = doc.get(field)
        if not isinstance(val, int) or isinstance(val, bool) or val < 1:
            raise BackupConflictError("invalid_format", f"Invalid positive integer for {field}: {val!r}")
    state = doc.get("state")
    if state not in STATES:
        raise BackupConflictError("invalid_format", f"Invalid state: {state!r}")
    next_action = doc.get("next_action")
    if next_action not in NEXT_ACTIONS:
        raise BackupConflictError("invalid_format", f"Invalid next_action: {next_action!r}")

    sub_id = doc.get("submission_id")
    sub_at = doc.get("submitted_at")
    if state in ("draft", "paused"):
        if sub_id or sub_at:
            raise BackupConflictError(
                "draft_leak",
                f"submission_id/submitted_at forbidden in unlocked state '{state}'",
            )
    else:
        if not isinstance(sub_id, str) or not sub_id.strip():
            raise BackupConflictError("receipt_conflict", f"submission_id required in state '{state}'")
        if not isinstance(sub_at, str) or not sub_at.strip():
            raise BackupConflictError("receipt_conflict", f"submitted_at required in state '{state}'")

    order = doc.get("question_order")
    if not isinstance(order, list) or not order or not all(isinstance(x, str) and x.strip() for x in order):
        raise BackupConflictError("invalid_format", "question_order must be non-empty list of IDs")
    if len(set(order)) != len(order):
        raise BackupConflictError("invalid_format", "Duplicate ID in question_order")

    cursor = doc.get("cursor_question_id")
    if cursor is not None and cursor not in order:
        raise BackupConflictError("invalid_format", f"cursor_question_id not in question_order: {cursor!r}")

    questions = doc.get("questions")
    if not isinstance(questions, list):
        raise BackupConflictError("invalid_format", "questions must be a list")
    seen_qids: set[str] = set()
    for q in questions:
        _validate_question(q, state, fmt=fmt)
        if q["id"] in seen_qids:
            raise BackupConflictError("invalid_format", f"Duplicate question id: {q['id']}")
        seen_qids.add(q["id"])
    if seen_qids != set(order):
        missing = [qid for qid in order if qid not in seen_qids]
        extra = sorted(seen_qids - set(order))
        raise BackupConflictError(
            "incomplete_questions",
            f"Questions mismatch with question_order (missing={missing}, extra={extra})",
        )

    for key in LIST_META_KEYS:
        if key in doc and doc[key] is not None:
            if not isinstance(doc[key], list) or not all(isinstance(x, str) for x in doc[key]):
                raise BackupConflictError("invalid_format", f"{key} must be a list of strings")

    history = doc.get("history") or []
    if not isinstance(history, list):
        raise BackupConflictError("invalid_format", "history must be a list")
    seen_receipts: set[str] = {sub_id} if sub_id else set()
    seen_rounds: set[int] = set()
    for h in history:
        if not isinstance(h, dict):
            raise BackupConflictError("invalid_format", "History entry must be a dict")
        hr = h.get("round")
        if not isinstance(hr, int) or isinstance(hr, bool) or hr < 1 or hr >= doc["round"]:
            raise BackupConflictError("invalid_format", f"Invalid history round: {hr!r}")
        if hr in seen_rounds:
            raise BackupConflictError("receipt_conflict", f"Duplicate history round: {hr}")
        seen_rounds.add(hr)
        hs = h.get("submission_id")
        ht = h.get("submitted_at")
        if not isinstance(hs, str) or not hs.strip() or not isinstance(ht, str) or not ht.strip():
            raise BackupConflictError("receipt_conflict", f"History round {hr} missing receipt id/time")
        if hs in seen_receipts:
            raise BackupConflictError("receipt_conflict", f"Duplicate submission_id across rounds: {hs}")
        seen_receipts.add(hs)
        answers = h.get("answers")
        if not isinstance(answers, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in answers.items()):
            raise BackupConflictError("invalid_format", f"History round {hr} has invalid answers")
        history_map_fields = ("statuses", "scores", "max_scores", "grading_bases", "hint_levels", "answer_revealed")
        if fmt == FORMAT_1_3:
            history_map_fields = history_map_fields + ("eval_sources", "grading_statuses", "exposure_phases")
        for field in history_map_fields:
            entries = h.get(field)
            if entries is not None and (not isinstance(entries, dict) or not entries.keys() <= answers.keys()):
                raise BackupConflictError("invalid_format", f"Invalid history {field} in round {hr}")
        scores = h.get("scores") or {}
        max_scores = h.get("max_scores") or {}
        statuses = h.get("statuses") or {}
        grading_bases = h.get("grading_bases") or {}
        hint_levels = h.get("hint_levels") or {}
        answer_revealed = h.get("answer_revealed") or {}
        eval_sources = h.get("eval_sources") or {}
        grading_statuses = h.get("grading_statuses") or {}
        exposure_phases = h.get("exposure_phases") or {}
        h_state = h.get("state")
        if h_state is not None and h_state not in LOCKED_STATES:
            raise BackupConflictError("invalid_format", f"Invalid history state for round {hr}: {h_state!r}")
        if fmt == FORMAT and (eval_sources or grading_statuses or exposure_phases):
            raise BackupConflictError("invalid_format", f"History round {hr} 1.3 summary fields require {FORMAT_1_3}")
        if h_state == "pending" and (scores or grading_bases or eval_sources):
            raise BackupConflictError("invalid_format", f"History round {hr} in pending state cannot carry scores or grading_bases")
        if not isinstance(grading_bases, dict) or not all(
            isinstance(k, str) and v in GRADING_BASES for k, v in grading_bases.items()
        ):
            raise BackupConflictError("invalid_format", f"Invalid history grading_bases in round {hr}")
        if not isinstance(hint_levels, dict) or not all(
            isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 4
            for k, v in hint_levels.items()
        ):
            raise BackupConflictError("invalid_format", f"Invalid history hint_levels in round {hr}")
        if not isinstance(answer_revealed, dict) or not all(
            isinstance(k, str) and isinstance(v, bool) for k, v in answer_revealed.items()
        ):
            raise BackupConflictError("invalid_format", f"Invalid history answer_revealed in round {hr}")
        if fmt == FORMAT:
            for qid in set(hint_levels) & set(answer_revealed):
                if (hint_levels[qid] == 4) != answer_revealed[qid]:
                    raise BackupConflictError("invalid_format", f"History hint_level/answer_revealed mismatch for {qid} in round {hr}")
        if fmt == FORMAT_1_3:
            if not isinstance(eval_sources, dict) or not all(
                isinstance(k, str) and v in EVAL_SOURCES for k, v in eval_sources.items()
            ):
                raise BackupConflictError("invalid_format", f"Invalid history eval_sources in round {hr}")
            if not isinstance(grading_statuses, dict) or not all(
                isinstance(k, str) and v in GRADING_STATUSES for k, v in grading_statuses.items()
            ):
                raise BackupConflictError("invalid_format", f"Invalid history grading_statuses in round {hr}")
            if h_state == "pending" and any(v != "ungraded" for v in grading_statuses.values()):
                raise BackupConflictError("invalid_format", f"History round {hr} in pending state cannot carry graded status")
            if not isinstance(exposure_phases, dict) or not all(
                isinstance(k, str) and v in EXPOSURE_PHASES for k, v in exposure_phases.items()
            ):
                raise BackupConflictError("invalid_format", f"Invalid history exposure_phases in round {hr}")
            for qid in set(grading_statuses) | set(exposure_phases):
                _check_flags(eval_sources.get(qid), grading_statuses.get(qid),
                             answer_revealed.get(qid, False), exposure_phases.get(qid))
        for qid, st in statuses.items():
            if st not in ("pending", "submitted", "retested"):
                raise BackupConflictError("invalid_format", f"Invalid history status for {qid}: {st!r}")
        for qid, sc in scores.items():
            ms = max_scores.get(qid)
            if not _is_num(sc) or not _is_num(ms) or not (0 <= sc <= ms):
                raise BackupConflictError("invalid_format", f"Invalid history score for {qid} in round {hr}")


def _render_question_block(q: dict, state: str, *, fmt: str = FORMAT) -> list[str]:
    lines = [f"[Q:{q['id']}]", f"type: {q['type']}", f"points: {_fmt_num(q['points'])}"]
    lines.extend(_encode_field("prompt", q["prompt"]))
    opt_order = q.get("option_order")
    opts = q.get("options")
    if opt_order and opts is not None:
        lines.append(f"option_order: {','.join(opt_order)}")
        for ok in opt_order:
            lines.extend(_encode_field(f"option.{ok}", opts[ok]))
    lines.extend(_encode_field("answer", q.get("answer", "")))
    lines.append(f"hint_level: {q.get('hint_level', 0)}")
    lines.append(f"answer_revealed: {'true' if q.get('answer_revealed', False) else 'false'}")
    if fmt == FORMAT_1_3 and q.get("exposure_phase") is not None:
        lines.append(f"exposure_phase: {q['exposure_phase']}")
    if state in GRADED_STATES:
        lines.append(f"status: {q['status']}")
        lines.append(f"score: {_fmt_num(q['score'])}")
        lines.append(f"max_score: {_fmt_num(q['max_score'])}")
        lines.append(f"grading_basis: {q['grading_basis']}")
        if fmt == FORMAT_1_3:
            if q.get("eval_source") is not None:
                lines.append(f"eval_source: {q['eval_source']}")
            if q.get("grading_status") is not None:
                lines.append(f"grading_status: {q['grading_status']}")
        if q.get("error_types"):
            lines.append(f"error_types: {','.join(q['error_types'])}")
        if q.get("feedback"):
            lines.extend(_encode_field("feedback", q["feedback"]))
    return lines


def _render_history_block(h: dict, *, fmt: str = FORMAT) -> list[str]:
    lines = [f"[HISTORY round={h['round']} submission_id={h['submission_id']} submitted_at={h['submitted_at']}]"]
    if h.get("state"):
        lines.append(f"state: {h['state']}")
    statuses = h.get("statuses") or {}
    scores = h.get("scores") or {}
    max_scores = h.get("max_scores") or {}
    bases = h.get("grading_bases") or {}
    hints = h.get("hint_levels") or {}
    reveals = h.get("answer_revealed") or {}
    eval_sources = h.get("eval_sources") or {}
    grading_statuses = h.get("grading_statuses") or {}
    exposure_phases = h.get("exposure_phases") or {}
    for qid in sorted(h["answers"]):
        lines.extend(_encode_field(f"answer.{qid}", h["answers"][qid]))
        if qid in statuses:
            lines.append(f"status.{qid}: {statuses[qid]}")
        if qid in hints:
            lines.append(f"hint_level.{qid}: {hints[qid]}")
        if qid in reveals:
            lines.append(f"answer_revealed.{qid}: {'true' if reveals[qid] else 'false'}")
        if fmt == FORMAT_1_3 and qid in exposure_phases:
            lines.append(f"exposure_phase.{qid}: {exposure_phases[qid]}")
        if qid in scores:
            lines.append(f"score.{qid}: {_fmt_num(scores[qid])}")
        if qid in max_scores:
            lines.append(f"max_score.{qid}: {_fmt_num(max_scores[qid])}")
        if qid in bases:
            lines.append(f"grading_basis.{qid}: {bases[qid]}")
        if fmt == FORMAT_1_3:
            if qid in eval_sources:
                lines.append(f"eval_source.{qid}: {eval_sources[qid]}")
            if qid in grading_statuses:
                lines.append(f"grading_status.{qid}: {grading_statuses[qid]}")
    return lines


def _render_envelope(doc: dict, index: int, total: int) -> list[str]:
    fmt = doc.get("format", FORMAT)
    return [
        START_MARKER,
        f"format: {fmt}",
        f"storage_scope: {doc['storage_scope']}",
        f"course: {doc['course']}",
        f"session_id: {doc['session_id']}",
        f"part: {index}/{total}",
        f"quiz_id: {doc['quiz_id']}",
        f"quiz_revision: {doc['quiz_revision']}",
        f"round: {doc['round']}",
        f"state: {doc['state']}",
    ]


def _render_meta(doc: dict) -> list[str]:
    lines: list[str] = []
    for key in ("strategy", "mode", "interaction_mode", "feedback_mode", "target"):
        if doc.get(key) is not None and doc.get(key) != "":
            lines.extend(_encode_field(key, str(doc[key])))
    cursor = doc.get("cursor_question_id")
    lines.append(f"cursor_question_id: {cursor if cursor is not None else 'none'}")
    lines.append(f"next_action: {doc['next_action']}")
    if doc.get("public_rules") is not None and doc.get("public_rules") != "":
        lines.extend(_encode_field("public_rules", doc["public_rules"]))
    lines.append(f"question_order: {','.join(doc['question_order'])}")
    if doc.get("submission_id"):
        lines.append(f"submission_id: {doc['submission_id']}")
    if doc.get("submitted_at"):
        lines.append(f"submitted_at: {doc['submitted_at']}")
    for key in LIST_META_KEYS:
        if doc.get(key):
            lines.extend(_encode_list(key, doc[key]))
    return lines


def format_short_card(doc: dict) -> str:
    """Format a plain-text short-line continuation card without tables, questions, or answers."""
    validate_backup(doc)
    cursor = doc.get("cursor_question_id") or "无"
    target = doc.get("target") or "未设"
    tasks = doc.get("unfinished_tasks") or []
    label = "1.3" if doc.get("format", FORMAT) == FORMAT_1_3 else "1.2"
    lines = [
        f"续学卡 {label}（仅定位）",
        f"课程：{doc['course']}",
        f"会话：{doc['session_id']}",
        f"保存范围：{doc['storage_scope']}",
        f"目标：{target}",
        f"题组：{doc['quiz_id']} rev.{doc['quiz_revision']} · 第 {doc['round']} 轮 · {doc['state']}",
        f"位置：{cursor}",
        f"待办：{len(tasks)} 项",
        f"下一步：{doc['next_action']}",
        "不含：原答、题干、选项及分数",
    ]
    return "\n".join(lines) + "\n"


def dump_backup(
    doc: dict,
    max_questions_per_part: int | None = None,
    max_chars_per_part: int | None = None,
) -> list[str]:
    """Validate and serialize a backup dict into one or more plain-text short-line parts."""
    validate_backup(doc)
    if max_questions_per_part is not None and max_questions_per_part < 1:
        raise BackupConflictError("invalid_format", "max_questions_per_part must be >= 1")
    if max_chars_per_part is not None and max_chars_per_part < 1:
        raise BackupConflictError("invalid_format", "max_chars_per_part must be >= 1")

    q_by_id = {q["id"]: q for q in doc["questions"]}
    ordered_questions = [q_by_id[qid] for qid in doc["question_order"]]
    meta_lines = _render_meta(doc)
    fmt = doc.get("format", FORMAT)
    history_lines: list[str] = []
    for h in doc.get("history") or []:
        history_lines.extend(_render_history_block(h, fmt=fmt))

    q_blocks = [_render_question_block(q, doc["state"], fmt=fmt) for q in ordered_questions]
    chunks: list[list[list[str]]] = []
    current: list[list[str]] = []

    def _estimate_len(idx: int, blocks: list[list[str]]) -> int:
        # Reserve width for 2-digit part index/total header & footer.
        body = _render_envelope(doc, idx, max(idx, 99))
        if idx == 1:
            body.extend(meta_lines)
        for blk in blocks:
            body.extend(blk)
        if idx == 1:
            body.extend(history_lines)
        body.append(f"=== END-PART {idx}/{max(idx, 99)} ===")
        return len("\n".join(body)) + 1

    for blk in q_blocks:
        if current:
            too_many_q = max_questions_per_part is not None and len(current) >= max_questions_per_part
            too_long = (
                max_chars_per_part is not None
                and _estimate_len(len(chunks) + 1, current + [blk]) > max_chars_per_part
            )
            if too_many_q or too_long:
                chunks.append(current)
                current = []
        current.append(blk)
    if current:
        chunks.append(current)

    total = len(chunks)
    parts: list[str] = []
    for idx, blocks in enumerate(chunks, start=1):
        lines = _render_envelope(doc, idx, total)
        if idx == 1:
            lines.extend(meta_lines)
        for blk in blocks:
            lines.extend(blk)
        if idx == 1:
            lines.extend(history_lines)
        lines.append(f"=== END-PART {idx}/{total} ===")
        parts.append("\n".join(lines) + "\n")
    return parts


def _read_kv_and_continuations(lines: list[str], start: int) -> tuple[str, str, int]:
    line = lines[start]
    if ":" not in line:
        raise BackupConflictError("invalid_format", f"Expected 'key: value' line, got: {line!r}")
    key, raw_val = line.split(":", 1)
    key = key.strip()
    if not key:
        raise BackupConflictError("invalid_format", f"Empty key on line: {line!r}")
    val = raw_val[1:] if raw_val.startswith(" ") else raw_val
    idx = start + 1
    cont: list[str] = []
    while idx < len(lines) and (lines[idx] == "  |" or lines[idx].startswith("  | ")):
        cont.append("" if lines[idx] == "  |" else lines[idx][4:])
        idx += 1
    if cont:
        if val != "":
            raise BackupConflictError("invalid_format", f"Unexpected inline and continuation value for {key}")
        return key, "\n".join(cont), idx
    return key, val, idx


def _parse_question_section(qid: str, raw_fields: dict[str, str], state: str, *, fmt: str = FORMAT) -> dict:
    for heavy in FORBIDDEN_1_3_HEAVY_KEYS:
        if heavy in raw_fields:
            raise BackupConflictError(
                "invalid_format",
                f"Heavy detail field '{heavy}' is forbidden in question {qid}",
            )
    if state in ("draft", "paused", "pending"):
        for forbidden in FORBIDDEN_DRAFT_KEYS:
            if forbidden in raw_fields:
                raise BackupConflictError(
                    "draft_leak",
                    f"Question {qid} contains forbidden field '{forbidden}' in state '{state}'",
                )
        if fmt == FORMAT_1_3:
            if "eval_source" in raw_fields:
                raise BackupConflictError(
                    "draft_leak",
                    f"Question {qid} cannot carry eval_source in state '{state}'",
                )
            if "grading_status" in raw_fields and raw_fields["grading_status"] != "ungraded":
                raise BackupConflictError(
                    "draft_leak",
                    f"Question {qid} cannot carry grading_status '{raw_fields['grading_status']}' in state '{state}'",
                )
    allowed = Q_ALLOWED_KEYS_1_3 if fmt == FORMAT_1_3 else Q_ALLOWED_KEYS
    options: dict[str, str] = {}
    opt_order: list[str] | None = None
    q: dict = {"id": qid}
    for key, val in raw_fields.items():
        if key.startswith("option."):
            opt_key = key[len("option."):]
            if not opt_key:
                raise BackupConflictError("invalid_format", f"Empty option key for {qid}")
            options[opt_key] = val
            continue
        if key not in allowed:
            raise BackupConflictError("invalid_format", f"Unknown field '{key}' in question {qid}")
        if key == "option_order":
            opt_order = [x for x in val.split(",") if x]
        elif key == "points":
            q["points"] = _parse_num(val, f"{qid}.points")
        elif key == "hint_level":
            if not val.isdigit():
                raise BackupConflictError("invalid_format", f"Invalid hint_level for {qid}: {val!r}")
            q["hint_level"] = int(val)
        elif key == "answer_revealed":
            q["answer_revealed"] = _parse_bool(val, f"{qid}.answer_revealed")
        elif key == "score":
            q["score"] = _parse_num(val, f"{qid}.score")
        elif key == "max_score":
            q["max_score"] = _parse_num(val, f"{qid}.max_score")
        elif key == "error_types":
            q["error_types"] = [x for x in val.split(",") if x]
        else:
            q[key] = val
    if options or opt_order is not None:
        q["options"] = options
        q["option_order"] = opt_order if opt_order is not None else []
    q.setdefault("answer", "")
    q.setdefault("hint_level", 0)
    q.setdefault("answer_revealed", False)
    _validate_question(q, state, fmt=fmt)
    return q


def _parse_history_section(
    header_round: int, sub_id: str, sub_at: str, raw_fields: dict[str, str], *, fmt: str = FORMAT
) -> dict:
    entry: dict = {
        "round": header_round,
        "submission_id": sub_id,
        "submitted_at": sub_at,
        "answers": {},
        "statuses": {},
        "scores": {},
        "max_scores": {},
        "grading_bases": {},
        "hint_levels": {},
        "answer_revealed": {},
    }
    if fmt == FORMAT_1_3:
        entry["eval_sources"] = {}
        entry["grading_statuses"] = {}
        entry["exposure_phases"] = {}
    for key, val in raw_fields.items():
        if key in FORBIDDEN_1_3_HEAVY_KEYS:
            raise BackupConflictError("invalid_format", f"Heavy detail field '{key}' is forbidden in history")
        if key == "state":
            entry["state"] = val
        elif key.startswith("answer."):
            entry["answers"][key[len("answer."):]] = val
        elif key.startswith("status."):
            entry["statuses"][key[len("status."):]] = val
        elif key.startswith("score."):
            qid = key[len("score."):]
            entry["scores"][qid] = _parse_num(val, f"history.score.{qid}")
        elif key.startswith("max_score."):
            qid = key[len("max_score."):]
            entry["max_scores"][qid] = _parse_num(val, f"history.max_score.{qid}")
        elif key.startswith("grading_basis."):
            entry["grading_bases"][key[len("grading_basis."):]] = val
        elif key.startswith("hint_level."):
            qid = key[len("hint_level."):]
            if not val.isdigit():
                raise BackupConflictError("invalid_format", f"Invalid history hint_level for {qid}")
            entry["hint_levels"][qid] = int(val)
        elif key.startswith("answer_revealed."):
            qid = key[len("answer_revealed."):]
            entry["answer_revealed"][qid] = _parse_bool(val, f"history.answer_revealed.{qid}")
        elif fmt == FORMAT_1_3 and key.startswith("eval_source."):
            entry["eval_sources"][key[len("eval_source."):]] = val
        elif fmt == FORMAT_1_3 and key.startswith("grading_status."):
            entry["grading_statuses"][key[len("grading_status."):]] = val
        elif fmt == FORMAT_1_3 and key.startswith("exposure_phase."):
            entry["exposure_phases"][key[len("exposure_phase."):]] = val
        else:
            raise BackupConflictError("invalid_format", f"Unknown history field '{key}'")
    return entry


def parse_part(text: str) -> dict:
    """Parse and strictly validate a single plain-text backup part."""
    if not isinstance(text, str):
        raise BackupConflictError("invalid_format", "Backup part must be text")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").splitlines()
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if len(lines) < 3 or lines[0] != START_MARKER:
        raise BackupConflictError("invalid_format", "Missing start marker")
    end_match = END_RE.match(lines[-1])
    if not end_match:
        raise BackupConflictError("invalid_format", "Missing or malformed end marker")
    end_idx, end_total = int(end_match.group(1)), int(end_match.group(2))
    body = lines[1:-1]

    envelope: dict[str, str] = {}
    meta: dict = {}
    questions: list[dict] = []
    history: list[dict] = []
    seen_qids: set[str] = set()
    section_kind: str | None = None
    section_args: tuple | None = None
    section_fields: dict[str, str] = {}

    def _flush_section() -> None:
        nonlocal section_kind, section_args, section_fields
        if section_kind is None:
            return
        state = envelope.get("state")
        if not state:
            raise BackupConflictError("invalid_format", "Envelope field 'state' must appear before sections")
        part_fmt = envelope.get("format", FORMAT)
        if part_fmt not in SUPPORTED_FORMATS:
            raise BackupConflictError("invalid_format", f"Unsupported format: {part_fmt!r}")
        if section_kind == "question":
            qid = section_args[0]
            if qid in seen_qids:
                raise BackupConflictError("part_conflict", f"Duplicate question [{qid}] within one part")
            seen_qids.add(qid)
            questions.append(_parse_question_section(qid, section_fields, state, fmt=part_fmt))
        elif section_kind == "history":
            history.append(_parse_history_section(*section_args, section_fields, fmt=part_fmt))
        section_kind = None
        section_args = None
        section_fields = {}

    idx = 0
    while idx < len(body):
        line = body[idx]
        if not line.strip():
            idx += 1
            continue
        qm = Q_HEADER_RE.match(line)
        if qm:
            _flush_section()
            section_kind = "question"
            section_args = (qm.group(1).strip(),)
            idx += 1
            continue
        hm = HIST_HEADER_RE.match(line)
        if hm:
            _flush_section()
            section_kind = "history"
            section_args = (int(hm.group(1)), hm.group(2), hm.group(3))
            idx += 1
            continue

        if section_kind is None:
            if ":" not in line:
                raise BackupConflictError("invalid_format", f"Unexpected line in header: {line!r}")
            peek_key = line.split(":", 1)[0].strip()
            if peek_key in LIST_META_KEYS:
                idx += 1
                items: list[str] = []
                while idx < len(body) and (body[idx] == "  |" or body[idx].startswith("  | ")):
                    items.append("" if body[idx] == "  |" else body[idx][4:])
                    idx += 1
                if peek_key in meta:
                    raise BackupConflictError("invalid_format", f"Duplicate header key: {peek_key}")
                meta[peek_key] = items
                continue
            key, val, idx = _read_kv_and_continuations(body, idx)
            if key in FORBIDDEN_1_3_HEAVY_KEYS:
                raise BackupConflictError("invalid_format", f"Heavy detail field '{key}' is forbidden in header")
            if key in FORBIDDEN_DRAFT_KEYS:
                raise BackupConflictError("draft_leak", f"Forbidden header key '{key}'")
            if key in ENVELOPE_KEYS or key == "part":
                if key in envelope:
                    raise BackupConflictError("invalid_format", f"Duplicate envelope key: {key}")
                envelope[key] = val
            elif key in META_KEYS:
                if key in meta:
                    raise BackupConflictError("invalid_format", f"Duplicate metadata key: {key}")
                meta[key] = val
            else:
                raise BackupConflictError("invalid_format", f"Unknown header key: {key}")
        else:
            key, val, idx = _read_kv_and_continuations(body, idx)
            if key in section_fields:
                raise BackupConflictError("invalid_format", f"Duplicate field '{key}' in section")
            section_fields[key] = val

    _flush_section()

    missing_env = [k for k in (*ENVELOPE_KEYS, "part") if k not in envelope]
    if missing_env:
        raise BackupConflictError("invalid_format", f"Missing envelope fields: {missing_env}")
    if envelope["format"] not in SUPPORTED_FORMATS:
        raise BackupConflictError("invalid_format", f"Unsupported format: {envelope['format']!r}")
    if envelope["storage_scope"] not in STORAGE_SCOPES:
        raise BackupConflictError("invalid_format", f"Invalid storage_scope: {envelope['storage_scope']!r}")
    if envelope["state"] not in STATES:
        raise BackupConflictError("invalid_format", f"Invalid state: {envelope['state']!r}")
    if envelope["state"] in ("draft", "paused") and ("submission_id" in meta or "submitted_at" in meta):
        raise BackupConflictError(
            "draft_leak",
            f"submission_id/submitted_at forbidden in unlocked state '{envelope['state']}'",
        )
    pm = PART_RE.match(envelope["part"])
    if not pm:
        raise BackupConflictError("invalid_format", f"Invalid part marker: {envelope['part']!r}")
    part_idx, part_total = int(pm.group(1)), int(pm.group(2))
    if part_idx != end_idx or part_total != end_total or not (1 <= part_idx <= part_total):
        raise BackupConflictError(
            "part_conflict",
            f"Part header {part_idx}/{part_total} does not match footer {end_idx}/{end_total}",
        )

    parsed_env = {
        "format": envelope["format"],
        "storage_scope": envelope["storage_scope"],
        "course": envelope["course"],
        "session_id": envelope["session_id"],
        "quiz_id": envelope["quiz_id"],
        "quiz_revision": _parse_pos_int(envelope["quiz_revision"], "quiz_revision"),
        "round": _parse_pos_int(envelope["round"], "round"),
        "state": envelope["state"],
    }
    if "question_order" in meta:
        meta["question_order"] = [x for x in meta["question_order"].split(",") if x]
    if "cursor_question_id" in meta and meta["cursor_question_id"] == "none":
        meta["cursor_question_id"] = None

    return {
        "part_index": part_idx,
        "part_total": part_total,
        "envelope": parsed_env,
        "meta": meta,
        "questions": questions,
        "history": history,
        "raw": "\n".join(lines) + "\n",
    }


def reassemble_parts(parts: list[str]) -> dict:
    """Reassemble and validate a complete set of backup parts."""
    if not parts:
        raise BackupConflictError("invalid_format", "No backup parts supplied")
    parsed_by_idx: dict[int, dict] = {}
    ref_env: dict | None = None
    ref_total: int | None = None

    for raw_part in parts:
        parsed = parse_part(raw_part)
        env = parsed["envelope"]
        if ref_env is None:
            ref_env = env
            ref_total = parsed["part_total"]
        else:
            if env["format"] != ref_env["format"]:
                raise BackupConflictError(
                    "part_conflict",
                    f"Format mismatch across parts: {env['format']!r} vs {ref_env['format']!r}",
                )
            if env["course"] != ref_env["course"]:
                raise BackupConflictError(
                    "course_mismatch",
                    f"Course mismatch across parts: {env['course']!r} vs {ref_env['course']!r}",
                )
            if env["session_id"] != ref_env["session_id"]:
                raise BackupConflictError(
                    "session_mismatch",
                    f"Session mismatch across parts: {env['session_id']!r} vs {ref_env['session_id']!r}",
                )
            if env["quiz_id"] != ref_env["quiz_id"] or env["quiz_revision"] != ref_env["quiz_revision"]:
                raise BackupConflictError(
                    "revision_conflict",
                    "Quiz id/revision mismatch across parts",
                )
            if env["round"] != ref_env["round"] or env["state"] != ref_env["state"]:
                raise BackupConflictError("part_conflict", "Round/state mismatch across parts")
            if env["storage_scope"] != ref_env["storage_scope"]:
                raise BackupConflictError("part_conflict", "storage_scope mismatch across parts")
            if parsed["part_total"] != ref_total:
                raise BackupConflictError(
                    "part_conflict",
                    f"part_total mismatch: {parsed['part_total']} vs {ref_total}",
                )

        idx = parsed["part_index"]
        if idx in parsed_by_idx:
            if parsed_by_idx[idx]["raw"] != parsed["raw"]:
                raise BackupConflictError("part_conflict", f"Conflicting duplicate content for part {idx}/{ref_total}")
            continue
        parsed_by_idx[idx] = parsed

    missing = [i for i in range(1, ref_total + 1) if i not in parsed_by_idx]
    if missing:
        raise BackupConflictError(
            "missing_part",
            f"Missing backup part(s): {missing} of {ref_total}; restore paused",
        )

    merged_meta: dict = {}
    q_by_id: dict[str, dict] = {}
    history: list[dict] = []
    for idx in range(1, ref_total + 1):
        p = parsed_by_idx[idx]
        for mk, mv in p["meta"].items():
            if mk in merged_meta and merged_meta[mk] != mv:
                code = "receipt_conflict" if mk in ("submission_id", "submitted_at") else "part_conflict"
                raise BackupConflictError(code, f"Metadata conflict across parts for '{mk}'")
            merged_meta[mk] = copy.deepcopy(mv)
        for q in p["questions"]:
            if q["id"] in q_by_id:
                raise BackupConflictError("part_conflict", f"Duplicate question '{q['id']}' across parts")
            q_by_id[q["id"]] = copy.deepcopy(q)
        for h in p["history"]:
            history.append(copy.deepcopy(h))

    if "question_order" not in merged_meta:
        raise BackupConflictError("invalid_format", "Missing question_order in backup metadata")
    ordered_questions = [q_by_id[qid] for qid in merged_meta["question_order"] if qid in q_by_id]
    doc = {
        **copy.deepcopy(ref_env),
        **merged_meta,
        "questions": ordered_questions,
        "history": sorted(history, key=lambda item: item["round"]),
    }
    validate_backup(doc)
    return doc


def _num_eq(a, b) -> bool:
    return _is_num(a) and _is_num(b) and float(a) == float(b)


def _check_score_maps_conflict(
    cur_map: dict,
    inc_map: dict,
    *,
    require_same_keys: bool,
    label: str,
    round_num: int,
) -> None:
    if require_same_keys and set(cur_map) != set(inc_map):
        raise BackupConflictError(
            "score_conflict",
            f"Historical {label} set conflict on round {round_num}",
        )
    for qid in set(cur_map) & set(inc_map):
        if not _num_eq(cur_map[qid], inc_map[qid]):
            raise BackupConflictError(
                "score_conflict",
                f"Historical {label} conflict on {qid} round {round_num}: "
                f"current={cur_map[qid]!r} vs incoming={inc_map[qid]!r}",
            )


def _round_records(doc: dict) -> dict[int, dict]:
    records: dict[int, dict] = {}
    for h in doc.get("history") or []:
        raw_state = h.get("state")
        if raw_state in LOCKED_STATES:
            h_state = raw_state
        else:
            inferred_graded = bool(h.get("scores")) or any(
                st in ("submitted", "retested") for st in (h.get("statuses") or {}).values()
            )
            h_state = "graded" if inferred_graded else "pending"
        records[h["round"]] = {
            "submission_id": h.get("submission_id"),
            "submitted_at": h.get("submitted_at"),
            "locked": True,
            "graded": h_state in GRADED_STATES,
            "state": h_state,
            "from_history": True,
            "answers": dict(h.get("answers") or {}),
            "scores": dict(h.get("scores") or {}),
            "max_scores": dict(h.get("max_scores") or {}),
            "statuses": dict(h.get("statuses") or {}),
            "grading_bases": dict(h.get("grading_bases") or {}),
            "hint_levels": dict(h.get("hint_levels") or {}),
            "answer_revealed": {
                k: bool(v) for k, v in (h.get("answer_revealed") or {}).items()
            },
            "eval_sources": dict(h.get("eval_sources") or {}),
            "grading_statuses": dict(h.get("grading_statuses") or {}),
            "exposure_phases": dict(h.get("exposure_phases") or {}),
        }
    records[doc["round"]] = {
        "submission_id": doc.get("submission_id"),
        "submitted_at": doc.get("submitted_at"),
        "locked": doc["state"] in LOCKED_STATES,
        "graded": doc["state"] in GRADED_STATES,
        "state": doc["state"],
        "from_history": False,
        "answers": {q["id"]: q.get("answer", "") for q in doc["questions"]},
        "scores": {q["id"]: q["score"] for q in doc["questions"] if "score" in q},
        "max_scores": {q["id"]: q["max_score"] for q in doc["questions"] if "max_score" in q},
        "statuses": {q["id"]: q["status"] for q in doc["questions"] if "status" in q},
        "grading_bases": {
            q["id"]: q["grading_basis"] for q in doc["questions"] if "grading_basis" in q
        },
        "hint_levels": {q["id"]: q.get("hint_level", 0) for q in doc["questions"]},
        "answer_revealed": {
            q["id"]: bool(q.get("answer_revealed", False)) for q in doc["questions"]
        },
        "eval_sources": {
            q["id"]: q["eval_source"] for q in doc["questions"] if q.get("eval_source") is not None
        },
        "grading_statuses": {
            q["id"]: q["grading_status"] for q in doc["questions"] if q.get("grading_status") is not None
        },
        "exposure_phases": {
            q["id"]: q["exposure_phase"] for q in doc["questions"] if q.get("exposure_phase") is not None
        },
    }
    return records


def restore_backup(parts: list[str], current: dict | None = None) -> dict:
    """Validate and restore backup parts without mutating current state on any conflict."""
    incoming = reassemble_parts(parts)
    if current is not None:
        if (
            current.get("format", FORMAT) == FORMAT_1_3
            and incoming.get("format", FORMAT) == FORMAT
            and _doc_has_1_3_fields(current)
        ):
            raise BackupConflictError(
                "format_downgrade",
                f"Cannot downgrade backup containing 1.3 summary fields from {FORMAT_1_3} to {FORMAT}",
            )
        if incoming["course"] != current.get("course"):
            raise BackupConflictError(
                "course_mismatch",
                f"Course mismatch: incoming={incoming['course']!r}, current={current.get('course')!r}",
            )
        if incoming["session_id"] != current.get("session_id"):
            raise BackupConflictError(
                "session_mismatch",
                f"Session mismatch: incoming={incoming['session_id']!r}, current={current.get('session_id')!r}",
            )
        if incoming["quiz_id"] == current.get("quiz_id"):
            if incoming["quiz_revision"] != current.get("quiz_revision"):
                raise BackupConflictError(
                    "revision_conflict",
                    f"Quiz revision mismatch for {incoming['quiz_id']}: "
                    f"{incoming['quiz_revision']} vs {current.get('quiz_revision')}",
                )
            inc_rounds = _round_records(incoming)
            cur_rounds = _round_records(current)
            for r, cur_rec in cur_rounds.items():
                if cur_rec["locked"] and r not in inc_rounds:
                    raise BackupConflictError(
                        "state_conflict",
                        f"Incoming backup omits locked round {r}",
                    )
            cur_by_receipt = {
                rec["submission_id"]: (r, rec)
                for r, rec in cur_rounds.items()
                if rec.get("submission_id")
            }
            for r, inc_rec in inc_rounds.items():
                inc_sid = inc_rec.get("submission_id")
                if inc_sid and inc_sid in cur_by_receipt:
                    cr, crec = cur_by_receipt[inc_sid]
                    if (
                        cr != r
                        or crec.get("submitted_at") != inc_rec.get("submitted_at")
                        or crec.get("answers") != inc_rec.get("answers")
                    ):
                        raise BackupConflictError(
                            "receipt_conflict",
                            f"Receipt '{inc_sid}' conflicts with existing record in round {cr}",
                        )
                    if crec["locked"] and STATE_RANK[inc_rec["state"]] < STATE_RANK[crec["state"]]:
                        raise BackupConflictError(
                            "state_conflict",
                            f"Cannot downgrade receipt '{inc_sid}' in round {cr} "
                            f"from '{crec['state']}' to '{inc_rec['state']}'",
                        )
                    if crec["graded"]:
                        if not inc_rec["graded"]:
                            raise BackupConflictError(
                                "state_conflict",
                                f"Cannot downgrade graded receipt '{inc_sid}' in round {cr} "
                                f"to '{inc_rec['state']}'",
                            )
                        _check_score_maps_conflict(
                            crec["scores"],
                            inc_rec["scores"],
                            require_same_keys=True,
                            label="score",
                            round_num=cr,
                        )
                        _check_score_maps_conflict(
                            crec["max_scores"],
                            inc_rec["max_scores"],
                            require_same_keys=True,
                            label="max_score",
                            round_num=cr,
                        )
                if r not in cur_rounds:
                    continue
                cur_rec = cur_rounds[r]
                cur_sid = cur_rec.get("submission_id")
                if inc_sid and cur_sid and inc_sid != cur_sid:
                    raise BackupConflictError(
                        "receipt_conflict",
                        f"Round {r} receipt conflict: {inc_sid!r} vs {cur_sid!r}",
                    )
                if (
                    cur_rec["locked"]
                    and inc_rec["locked"]
                    and cur_rec.get("submitted_at") != inc_rec.get("submitted_at")
                ):
                    raise BackupConflictError(
                        "receipt_conflict",
                        f"Round {r} submitted_at conflict: "
                        f"{inc_rec.get('submitted_at')!r} vs {cur_rec.get('submitted_at')!r}",
                    )
                if cur_rec["locked"] and not inc_rec["locked"]:
                    raise BackupConflictError(
                        "state_conflict",
                        f"Cannot overwrite locked round {r} with unlocked state '{incoming['state']}'",
                    )
                if cur_rec["locked"] and STATE_RANK[inc_rec["state"]] < STATE_RANK[cur_rec["state"]]:
                    raise BackupConflictError(
                        "state_conflict",
                        f"Cannot downgrade locked round {r} from '{cur_rec['state']}' to '{inc_rec['state']}'",
                    )
                either_locked = cur_rec["locked"] or inc_rec["locked"]
                for qid in set(inc_rec["answers"]) & set(cur_rec["answers"]):
                    inc_ans = inc_rec["answers"][qid]
                    cur_ans = cur_rec["answers"][qid]
                    if inc_ans == cur_ans:
                        continue
                    if either_locked or cur_ans != "":
                        raise BackupConflictError(
                            "answer_conflict",
                            f"Original answer conflict on {qid} round {r}: "
                            f"current={cur_ans!r} vs incoming={inc_ans!r}",
                        )
                both_graded = cur_rec["graded"] and inc_rec["graded"]
                if both_graded or (cur_rec["scores"] and inc_rec["scores"]):
                    _check_score_maps_conflict(
                        cur_rec["scores"],
                        inc_rec["scores"],
                        require_same_keys=both_graded,
                        label="score",
                        round_num=r,
                    )
                    _check_score_maps_conflict(
                        cur_rec["max_scores"],
                        inc_rec["max_scores"],
                        require_same_keys=both_graded,
                        label="max_score",
                        round_num=r,
                    )
                if both_graded:
                    for qid, cur_st in cur_rec["statuses"].items():
                        if qid not in inc_rec["statuses"] or inc_rec["statuses"][qid] != cur_st:
                            raise BackupConflictError(
                                "score_conflict",
                                f"Historical status conflict or deletion on {qid} round {r}: "
                                f"current={cur_st!r} vs incoming={inc_rec['statuses'].get(qid)!r}",
                            )
                    for qid, cur_gb in cur_rec["grading_bases"].items():
                        if qid not in inc_rec["grading_bases"] or inc_rec["grading_bases"][qid] != cur_gb:
                            raise BackupConflictError(
                                "score_conflict",
                                f"Historical grading_basis conflict or deletion on {qid} round {r}: "
                                f"current={cur_gb!r} vs incoming={inc_rec['grading_bases'].get(qid)!r}",
                            )
                    for qid, cur_es in cur_rec["eval_sources"].items():
                        if qid not in inc_rec["eval_sources"] or inc_rec["eval_sources"][qid] != cur_es:
                            raise BackupConflictError(
                                "score_conflict",
                                f"Historical eval_source conflict or deletion on {qid} round {r}: "
                                f"current={cur_es!r} vs incoming={inc_rec['eval_sources'].get(qid)!r}",
                            )
                    for qid, cur_gs in cur_rec["grading_statuses"].items():
                        inc_gs = inc_rec["grading_statuses"].get(qid)
                        if cur_gs == "verified" and inc_gs == "provisional":
                            raise BackupConflictError(
                                "state_conflict",
                                f"Cannot downgrade grading_status on {qid} round {r} from 'verified' to 'provisional'",
                            )
                        if inc_gs != cur_gs:
                            raise BackupConflictError(
                                "score_conflict",
                                f"Historical grading_status conflict or deletion on {qid} round {r}: "
                                f"current={cur_gs!r} vs incoming={inc_gs!r}",
                            )
                if cur_rec["locked"]:
                    for qid, cur_hl in cur_rec["hint_levels"].items():
                        if qid not in inc_rec["hint_levels"] or inc_rec["hint_levels"][qid] != cur_hl:
                            raise BackupConflictError(
                                "state_conflict",
                                f"Hint state conflict or deletion on locked round {r} question {qid}",
                            )
                    for qid, cur_rev in cur_rec["answer_revealed"].items():
                        if qid not in inc_rec["answer_revealed"] or inc_rec["answer_revealed"][qid] != cur_rev:
                            raise BackupConflictError(
                                "state_conflict",
                                f"Reveal state conflict or deletion on locked round {r} question {qid}",
                            )
                    for qid, cur_ep in cur_rec["exposure_phases"].items():
                        if qid not in inc_rec["exposure_phases"] or inc_rec["exposure_phases"][qid] != cur_ep:
                            raise BackupConflictError(
                                "state_conflict",
                                f"Exposure phase conflict or deletion on locked round {r} question {qid}",
                            )
    return copy.deepcopy(incoming)


def _read_file_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Adaptive Review mobile text backup validator")
    sub = parser.add_subparsers(dest="command", required=True)

    p_verify = sub.add_parser("verify", help="Verify and reassemble one or more backup parts")
    p_verify.add_argument("parts", nargs="+")
    p_verify.add_argument("--current", default=None, help="Existing backup part to check conflicts against")

    p_split = sub.add_parser("split", help="Split a backup part at question boundaries")
    p_split.add_argument("input")
    p_split.add_argument("--out-dir", required=True)
    p_split.add_argument("--max-questions", type=int, default=None)
    p_split.add_argument("--max-chars", type=int, default=None)
    return parser


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    try:
        if args.command == "verify":
            raw_parts = [_read_file_text(Path(p)) for p in args.parts]
            current = reassemble_parts([_read_file_text(Path(args.current))]) if args.current else None
            doc = restore_backup(raw_parts, current=current)
            print(
                f"OK: verified {doc['course']} ({doc['session_id']}) "
                f"round={doc['round']} state={doc['state']} questions={len(doc['questions'])}"
            )
        elif args.command == "split":
            doc = reassemble_parts([_read_file_text(Path(args.input))])
            parts = dump_backup(
                doc,
                max_questions_per_part=args.max_questions,
                max_chars_per_part=args.max_chars,
            )
            out_dir = Path(args.out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            total = len(parts)
            targets = [out_dir / f"part-{i}-of-{total}.txt" for i in range(1, total + 1)]
            for path in targets:
                if path.exists():
                    raise BackupConflictError("file_exists", f"Refusing to overwrite existing file: {path}")
            for path, content in zip(targets, parts):
                with path.open("x", encoding="utf-8", newline="\n") as fh:
                    fh.write(content)
            print(f"OK: wrote {total} part(s) to {out_dir}")
    except BackupConflictError as exc:
        print(f"ERROR [{exc.code}]: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"ERROR [io_error]: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
