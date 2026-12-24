"""Tests for Stage 03 archive interoperability, split-brain merge, and Stage 02 bridge."""
import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import convert_sheet as cs  # noqa: E402
import merge_progress as mp  # noqa: E402
import mobile_backup as mb  # noqa: E402
from test_mobile_backup import demo_draft as mobile_demo_draft  # noqa: E402
from test_progress import sample, validate  # noqa: E402


def _formal_snapshot(quiz_id="quiz-02", qid="q-new", ans="步骤=100×4=400元", receipt_id="sub-02", course=None, session_id=None):
    data = {
        "kind": "answer-sheet",
        "id": quiz_id,
        "revision": 1,
        "title": "计算卷",
        "target": 4,
        "rules": "按步骤计分。",
        "items": [{"id": qid, "text": "计算总价", "chapter": "示例知识节点（请替换为实际考点）", "points": 5}],
    }
    if course is not None:
        data["course"] = course
    if session_id is not None:
        data["session_id"] = session_id
    receipt = {"id": receipt_id, "at": "2026-12-24T08:00:00Z"} if receipt_id else None
    answers = {"q0": ans}
    history = [{"round": 1, "receipt": receipt, "answers": answers}] if receipt else []
    return {
        "format": "adaptive-ui-1.2",
        "data": data,
        "answers": answers,
        "history": history,
        "round": 1,
        "current": 0,
        "fold": [],
        "star": [],
        "order": [0],
        "filters": ["全部", "全部章节", "全部题型"],
        "state": "pending" if receipt else "draft",
        "receipt": receipt,
    }


class InteropTests(unittest.TestCase):
    def test_import_into_course_archives_finished_quiz_and_is_idempotent(self):
        base = sample()
        base["quiz"].update(state="graded", current_round=1, submission_id="sub-01")
        base["attempts"][0].update(
            status="submitted",
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-12-23T08:00:00Z",
        )
        before = deepcopy(base)
        snap = _formal_snapshot(course=base["meta"]["course"], session_id=base["session_id"])

        plan1 = cs.plan_import_into_course(snap, base)
        self.assertEqual(plan1["conflicts"], [])
        self.assertEqual(base, before)  # preview never mutates caller
        self.assertEqual(plan1["added"]["quizzes"], ["quiz-02"])
        merged = plan1["merged"]
        self.assertEqual(len(merged["quiz_history"]), 1)
        self.assertEqual(merged["quiz_history"][0]["id"], "z")
        self.assertEqual(merged["quiz"]["id"], "quiz-02")
        self.assertEqual(len(merged["topics"]), 1)  # reused matching chapter topic

        # Re-importing the exact same snapshot must be idempotent (no duplicate score/attempt).
        plan2 = cs.plan_import_into_course(snap, merged)
        self.assertEqual(plan2["conflicts"], [])
        self.assertEqual(plan2["added"]["attempts"], [])
        self.assertTrue(plan2["duplicates"])
        self.assertEqual(len(plan2["merged"]["attempts"]), len(merged["attempts"]))

    def test_import_conflicts_fail_closed(self):
        base = sample()
        base["quiz"].update(state="graded", current_round=1, submission_id="sub-01")
        base["attempts"][0].update(
            status="submitted",
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-12-23T08:00:00Z",
        )
        # Cross-course rejected
        bad_course = _formal_snapshot(course="另一门课", session_id=base["session_id"])
        self.assertTrue(cs.plan_import_into_course(bad_course, base)["conflicts"])

        # Same submission_id reused by another quiz rejected
        bad_receipt = _formal_snapshot(receipt_id="sub-01")
        self.assertTrue(cs.plan_import_into_course(bad_receipt, base)["conflicts"])

        # Active draft blocks importing a brand-new quiz
        draft_base = sample()
        self.assertTrue(cs.plan_import_into_course(_formal_snapshot(), draft_base)["conflicts"])

    def test_split_brain_merge_dedup_and_updated_at_ignored(self):
        left = sample()
        left["quiz"].update(state="graded", current_round=1, submission_id="sub-01")
        left["attempts"][0].update(
            status="submitted",
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-12-23T08:00:00Z",
        )
        left["quick_notes"] = ["先记公式"]
        left["meta"]["updated_at"] = "2026-12-23T09:00:00Z"

        # Right archived quiz 'z' and opened a new quiz 'quiz-02' with a newer updated_at.
        right = cs.import_into_course(_formal_snapshot(quiz_id="quiz-02", qid="q-new"), left)
        right["quick_notes"] = ["先记公式", "注意单位"]
        right["meta"]["updated_at"] = "2026-12-24T09:00:00Z"

        merged = mp.merge(left, right)
        self.assertEqual(merged["quiz"]["id"], "quiz-02")
        self.assertEqual([q["id"] for q in merged["quiz_history"]], ["z"])
        self.assertEqual(merged["quick_notes"], ["先记公式", "注意单位"])

        # Merging again must not duplicate notes or attempts.
        merged2 = mp.merge(merged, right)
        self.assertEqual(merged2["quick_notes"], ["先记公式", "注意单位"])
        self.assertEqual(len(merged2["attempts"]), len(merged["attempts"]))

    def test_merge_divergent_answer_preserves_both_in_conflict(self):
        left = sample()
        right = deepcopy(left)
        right["attempts"][0]["original_answer"] = "999"
        plan = mp.plan_merge(left, right)
        self.assertIsNone(plan["merged"])
        self.assertEqual(len(plan["conflicts"]), 1)
        c = plan["conflicts"][0]
        self.assertEqual(c["left"]["original_answer"], "1000")
        self.assertEqual(c["right"]["original_answer"], "999")

    def test_stage02_mobile_backup_bridge_to_merge(self):
        parts = mb.dump_backup(mobile_demo_draft(), max_questions_per_part=2)
        restored = mb.restore_backup([parts[1], parts[0]])
        doc1 = cs.mobile_backup_to_progress(restored)
        validate(doc1)
        doc2 = deepcopy(doc1)
        doc2["quick_notes"] = ["来自手机的备注"]
        merged = mp.merge(doc1, doc2)
        self.assertEqual(merged["quick_notes"], ["来自手机的备注"])
        self.assertEqual(len(merged["attempts"]), 3)

    def test_cli_preview_writes_no_file(self):
        base = sample()
        base["quiz"].update(state="graded", current_round=1, submission_id="sub-01")
        base["attempts"][0].update(
            status="submitted",
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-12-23T08:00:00Z",
        )
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            existing_p = t / "course.json"
            snap_p = t / "snap.json"
            existing_p.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
            snap_p.write_text(json.dumps(_formal_snapshot(), ensure_ascii=False), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts/convert_sheet.py"), str(snap_p), "--into", str(existing_p), "--preview", "--unassisted"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            summary = json.loads(proc.stdout)
            self.assertEqual(summary["added"]["quizzes"], ["quiz-02"])
            self.assertEqual(summary["conflicts"], [])

            proc_merge = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts/merge_progress.py"), str(existing_p), str(existing_p), "--preview"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc_merge.returncode, 0, proc_merge.stderr)
            msum = json.loads(proc_merge.stdout)
            self.assertEqual(msum["conflicts"], [])
            self.assertTrue(msum["duplicates"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
