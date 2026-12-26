"""Tests for Stage 03 archive interoperability, split-brain merge, and Stage 02 bridge."""
import json
import shutil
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
from test_mobile_backup import demo_draft as mobile_demo_draft, demo_graded_round2 as mobile_demo_graded  # noqa: E402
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

    def test_merge_does_not_revive_revoked_mastery_or_evidence(self):
        base = sample()
        quiz = base["quiz"]
        quiz["questions"].append(dict(quiz["questions"][0], id="q2", prompt="变式"))
        quiz["question_order"].append("q2")
        base["attempts"][0].update(
            status="submitted",
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-10-01T01:00:00Z",
        )
        base["attempts"].append(
            dict(
                base["attempts"][0],
                id="b",
                question_id="q2",
                delayed_variant=True,
                submitted_at="2026-10-02T01:00:00Z",
            )
        )
        left = deepcopy(base)
        left["topics"][0].update(
            mastery="mastered",
            evidence_attempt_ids=["a", "b"],
            independent_success_count=2,
            delayed_success_count=1,
        )

        # Case 1: revoked b -> proficient with ["a"]
        revoked_prof = deepcopy(base)
        revoked_prof["topics"][0].update(
            mastery="proficient",
            evidence_attempt_ids=["a"],
            independent_success_count=1,
            delayed_success_count=0,
        )
        for p in (mp.plan_merge(left, revoked_prof), mp.plan_merge(revoked_prof, left)):
            self.assertIsNone(p["merged"])
            codes = {c["code"] for c in p["conflicts"]}
            self.assertIn("evidence_conflict", codes)
            self.assertIn("mastery_conflict", codes)

        # Case 2: revoked all -> developing with []
        revoked_dev = deepcopy(base)
        revoked_dev["topics"][0].update(
            mastery="developing",
            evidence_attempt_ids=[],
            independent_success_count=0,
            delayed_success_count=0,
        )
        for p in (mp.plan_merge(left, revoked_dev), mp.plan_merge(revoked_dev, left)):
            self.assertIsNone(p["merged"])
            codes = {c["code"] for c in p["conflicts"]}
            self.assertIn("evidence_conflict", codes)
            self.assertIn("mastery_conflict", codes)

    def test_merge_same_attempts_mastery_divergence_conflicts(self):
        left = sample()
        left["attempts"][0].update(
            status="submitted",
            score=0,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-10-01T01:00:00Z",
        )
        left["topics"][0]["mastery"] = "weak"
        right = deepcopy(left)
        right["topics"][0]["mastery"] = "developing"

        for p in (mp.plan_merge(left, right), mp.plan_merge(right, left)):
            self.assertIsNone(p["merged"])
            self.assertEqual([c["code"] for c in p["conflicts"]], ["mastery_conflict"])

    def test_merge_fast_forward_new_delayed_variant_updates_stats_idempotently(self):
        left = sample()
        quiz = left["quiz"]
        quiz["questions"].append(dict(quiz["questions"][0], id="q2", prompt="变式"))
        quiz["question_order"].append("q2")
        left["attempts"][0].update(
            status="submitted",
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-10-01T01:00:00Z",
        )
        left["topics"][0].update(
            mastery="proficient",
            evidence_attempt_ids=["a"],
            independent_success_count=1,
            delayed_success_count=0,
            last_independent_success_at="2026-10-01T01:00:00+00:00",
            last_delayed_test_at=None,
        )

        right = deepcopy(left)
        right["attempts"].append(
            dict(
                right["attempts"][0],
                id="b",
                question_id="q2",
                delayed_variant=True,
                submitted_at="2026-10-02T01:00:00Z",
            )
        )
        right["topics"][0].update(
            mastery="mastered",
            evidence_attempt_ids=["a", "b"],
            independent_success_count=2,
            delayed_success_count=1,
            last_independent_success_at="2026-10-02T01:00:00+00:00",
            last_delayed_test_at="2026-10-02T01:00:00+00:00",
        )

        merged = mp.merge(left, right)
        topic = merged["topics"][0]
        self.assertEqual(topic["mastery"], "mastered")
        self.assertEqual(topic["evidence_attempt_ids"], ["a", "b"])
        self.assertEqual(topic["independent_success_count"], 2)
        self.assertEqual(topic["delayed_success_count"], 1)
        self.assertEqual(topic["last_delayed_test_at"], "2026-10-02T01:00:00+00:00")

        merged_again = mp.merge(merged, right)
        self.assertEqual(merged_again["topics"][0], topic)
        self.assertEqual(len(merged_again["attempts"]), 2)

    def test_mobile_backup_bridge_reimport_is_idempotent(self):
        parts = mb.dump_backup(mobile_demo_graded(), max_questions_per_part=2)
        raw1 = cs.mobile_backup_to_progress(mb.restore_backup([parts[1], parts[0]]))
        raw2 = cs.mobile_backup_to_progress(mb.restore_backup([parts[0], parts[1]]))
        merged_raw = mp.merge(raw1, raw2)
        self.assertEqual(len(merged_raw["attempts"]), 6)
        self.assertEqual(sum(a["score"] for a in merged_raw["attempts"]), 18)

        ev_doc = deepcopy(merged_raw)
        ev_doc["topics"][0].update(
            mastery="proficient",
            evidence_attempt_ids=["R1-DEMO-Q2", "R1-DEMO-Q3"],
            independent_success_count=2,
            delayed_success_count=0,
            last_independent_success_at="2026-12-23T12:00:00+00:00",
        )
        validate(ev_doc)
        plan = mp.plan_merge(ev_doc, deepcopy(ev_doc))
        self.assertEqual(plan["conflicts"], [])
        self.assertTrue(plan["duplicates"])
        remerged = plan["merged"]
        self.assertEqual(len(remerged["attempts"]), 6)
        self.assertEqual(sum(a["score"] for a in remerged["attempts"]), 18)
        self.assertEqual(remerged["topics"][0]["independent_success_count"], 2)
        self.assertEqual(remerged["topics"][0]["delayed_success_count"], 0)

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

    @unittest.skipUnless(shutil.which("node"), "node is required to execute generated UI serializer")
    def test_ui_mobile_text_receipt_interop(self):
        script = r"""
const fs=require('node:fs'),vm=require('node:vm');
const [pageName, stateJson] = process.argv.slice(1);
const html=fs.readFileSync(pageName,'utf8');
const js=html.split('<script>').pop().split('</script>')[0];
const helper=js.slice(js.indexOf('function encField('),js.indexOf('// end helpers'));
const dataDecl=js.match(/const DATA=.*;/)[0];
const out=vm.runInNewContext(
  dataDecl+
  `const items=DATA.items,kind=DATA.kind,key=i=>'q'+i,s=${stateJson},ans=i=>s.answers[key(i)];`+
  helper+';mobileText()'
);
process.stdout.write(out);
"""
        def export_text(name: str, state: dict) -> str:
            page = ROOT / "assets" / "ui" / f"{name}.html"
            proc = subprocess.run(
                ["node", "-e", script, str(page), json.dumps(state, ensure_ascii=False)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            return proc.stdout

        # 1. quiz-group draft -> pending round 1 -> round 2 with history -> tamper rejected
        draft_txt = export_text("quiz-group", {
            "round": 1, "current": 0, "state": "draft", "receipt": None,
            "answers": {"q0": ["B"], "q1": ["A", "C"]}, "history": [],
        })
        draft_doc = mb.restore_backup([draft_txt])
        self.assertEqual(draft_doc["state"], "draft")
        self.assertIsNone(draft_doc.get("submission_id"))

        rec1 = {"id": "sub-r1", "at": "2026-12-26T02:00:00Z"}
        p1_txt = export_text("quiz-group", {
            "round": 1, "current": 0, "state": "pending", "receipt": rec1,
            "answers": {"q0": ["B"], "q1": ["A", "C"]},
            "history": [{"round": 1, "receipt": rec1, "answers": {"q0": ["B"], "q1": ["A", "C"]}}],
        })
        p1_doc = mb.restore_backup([p1_txt], current=draft_doc)
        self.assertEqual(p1_doc["state"], "pending")
        self.assertEqual(p1_doc["submission_id"], "sub-r1")

        # Idempotent replay of exact locked round-1 receipt succeeds.
        mb.restore_backup([p1_txt], current=p1_doc)

        r2_txt = export_text("quiz-group", {
            "round": 2, "current": 0, "state": "draft", "receipt": None,
            "answers": {"q0": ["C"]},
            "history": [{"round": 1, "receipt": rec1, "answers": {"q0": ["B"], "q1": ["A", "C"]}}],
        })
        r2_doc = mb.restore_backup([r2_txt], current=p1_doc)
        self.assertEqual(r2_doc["round"], 2)
        self.assertEqual(len(r2_doc["history"]), 1)

        tampered = r2_txt.replace("answer.t1: B", "answer.t1: A")
        with self.assertRaises(mb.BackupConflictError) as ctx:
            mb.restore_backup([tampered], current=p1_doc)
        self.assertEqual(ctx.exception.code, "receipt_conflict")

        # 2. answer-sheet multiline calculation answer round-trips verbatim.
        calc_ans = "R = h²S\n0.30 × 12 = 3.6 kg\n\n|核对行"
        as_txt = export_text("answer-sheet", {
            "round": 1, "current": 0, "state": "pending", "receipt": rec1,
            "answers": {"q0": calc_ans},
            "history": [{"round": 1, "receipt": rec1, "answers": {"q0": calc_ans}}],
        })
        as_doc = mb.restore_backup([as_txt])
        self.assertEqual(as_doc["questions"][0]["answer"], calc_ans)
        self.assertEqual(as_doc["questions"][0]["type"], "calculation")


if __name__ == "__main__":
    unittest.main(verbosity=2)
