"""Regression tests for plain-text short-line segmented mobile backups."""
import copy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import mobile_backup as mb  # noqa: E402


def demo_draft() -> dict:
    return {
        "format": mb.FORMAT,
        "storage_scope": "chat_only",
        "course": "演示统计",
        "session_id": "DEMO-MOBILE-01",
        "quiz_id": "demo-quiz-01",
        "quiz_revision": 1,
        "round": 1,
        "state": "draft",
        "strategy": "sprint",
        "mode": "chapter_review",
        "interaction_mode": "quiz_group",
        "feedback_mode": "formal",
        "target": "8/10",
        "cursor_question_id": "Q3",
        "next_action": "resume",
        "public_rules": "多选全对才得分，计算题按公式/代入/数值/单位采分。",
        "question_order": ["Q1", "Q2", "Q3"],
        "unfinished_tasks": ["正式交卷前核对单位"],
        "questions": [
            {
                "id": "Q1",
                "type": "single_choice",
                "points": 2,
                "prompt": "2、4、6 的平均值是？",
                "option_order": ["A", "B", "C"],
                "options": {"A": "2", "B": "4", "C": "6"},
                "answer": "A",
                "hint_level": 0,
                "answer_revealed": False,
            },
            {
                "id": "Q2",
                "type": "multiple_choice",
                "points": 3,
                "prompt": "哪些换算正确？",
                "option_order": ["A", "B", "C"],
                "options": {"A": "1 kg=1000 g", "B": "1 m=100 cm", "C": "1 h=100 s"},
                "answer": "AB",
                "hint_level": 0,
                "answer_revealed": False,
            },
            {
                "id": "Q3",
                "type": "calculation",
                "points": 5,
                "prompt": "单价100元、数量4件，总价多少？\n请写公式、代入、结果与单位。",
                "answer": "总价=单价×数量\n100×4=400元",
                "hint_level": 0,
                "answer_revealed": False,
            },
        ],
        "history": [],
    }


def demo_graded_round2() -> dict:
    doc = demo_draft()
    doc["round"] = 2
    doc["state"] = "graded"
    doc["submission_id"] = "R2-DEMO"
    doc["submitted_at"] = "2026-12-24T09:00:00Z"
    doc["history"] = [
        {
            "round": 1,
            "submission_id": "R1-DEMO",
            "submitted_at": "2026-12-23T12:00:00Z",
            "state": "graded",
            "answers": {"Q1": "A", "Q2": "AB", "Q3": "总价=单价×数量\n100×4=400元"},
            "statuses": {"Q1": "submitted", "Q2": "submitted", "Q3": "submitted"},
            "scores": {"Q1": 0, "Q2": 3, "Q3": 5},
            "max_scores": {"Q1": 2, "Q2": 3, "Q3": 5},
            "grading_bases": {
                "Q1": "simulated_rubric",
                "Q2": "simulated_rubric",
                "Q3": "simulated_rubric",
            },
        }
    ]
    for q, score in zip(doc["questions"], (2, 3, 5)):
        q["status"] = "retested"
        q["score"] = score
        q["max_score"] = q["points"]
        q["grading_basis"] = "simulated_rubric"
    doc["questions"][0]["answer"] = "B"
    return doc


class MobileBackupTests(unittest.TestCase):
    def assertBackupError(self, expected_code: str, fn, *args, **kwargs):
        with self.assertRaises(mb.BackupConflictError) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.code, expected_code)

    def test_synthetic_draft_single_and_multipart_roundtrip(self):
        doc = demo_draft()
        single = mb.dump_backup(doc)
        self.assertEqual(len(single), 1)
        restored_single = mb.restore_backup(single)
        self.assertEqual(restored_single, doc)

        parts = mb.dump_backup(doc, max_questions_per_part=2)
        self.assertEqual(len(parts), 2)
        self.assertIn("part: 1/2", parts[0])
        self.assertIn("part: 2/2", parts[1])

        # Out-of-order and idempotent duplicate parts must still restore cleanly.
        restored = mb.restore_backup([parts[1], parts[0], parts[0]])
        self.assertEqual(restored["course"], "演示统计")
        self.assertEqual(restored["session_id"], "DEMO-MOBILE-01")
        self.assertEqual(restored["storage_scope"], "chat_only")
        self.assertEqual(restored["question_order"], ["Q1", "Q2", "Q3"])
        self.assertEqual(restored["questions"][0]["option_order"], ["A", "B", "C"])
        self.assertEqual([q["points"] for q in restored["questions"]], [2, 3, 5])
        self.assertEqual(restored["questions"][2]["answer"], "总价=单价×数量\n100×4=400元")
        self.assertEqual(restored["round"], 1)
        self.assertEqual(restored["state"], "draft")
        self.assertEqual(restored["cursor_question_id"], "Q3")

    def test_missing_part_pauses_without_mutating_current(self):
        doc = demo_draft()
        current = copy.deepcopy(doc)
        parts2 = mb.dump_backup(doc, max_questions_per_part=2)
        self.assertBackupError("missing_part", mb.restore_backup, [parts2[1]], current=current)
        self.assertEqual(current, doc)

        parts3 = mb.dump_backup(doc, max_questions_per_part=1)
        self.assertEqual(len(parts3), 3)
        self.assertBackupError("missing_part", mb.restore_backup, [parts3[0], parts3[2]], current=current)
        self.assertEqual(current, doc)

    def test_conflicting_duplicate_part_pauses(self):
        doc = demo_draft()
        current = copy.deepcopy(doc)
        parts = mb.dump_backup(doc, max_questions_per_part=2)
        tampered = parts[0].replace("answer: A", "answer: C", 1)
        self.assertBackupError("part_conflict", mb.restore_backup, [parts[0], tampered, parts[1]], current=current)
        self.assertEqual(current, doc)

    def test_course_and_session_mismatch_pause(self):
        doc = demo_draft()
        current = copy.deepcopy(doc)
        other_course = copy.deepcopy(doc)
        other_course["course"] = "动物育种学"
        self.assertBackupError(
            "course_mismatch", mb.restore_backup, mb.dump_backup(other_course), current=current
        )
        other_session = copy.deepcopy(doc)
        other_session["session_id"] = "DEMO-MOBILE-02"
        self.assertBackupError(
            "session_mismatch", mb.restore_backup, mb.dump_backup(other_session), current=current
        )
        self.assertEqual(current, doc)

    def test_receipt_conflict_and_state_downgrade_pause(self):
        locked = demo_draft()
        locked["state"] = "pending"
        locked["submission_id"] = "R1-A"
        locked["submitted_at"] = "2026-12-24T08:00:00Z"
        current = copy.deepcopy(locked)

        # Same round with different submission_id
        other_receipt = copy.deepcopy(locked)
        other_receipt["submission_id"] = "R1-B"
        self.assertBackupError(
            "receipt_conflict", mb.restore_backup, mb.dump_backup(other_receipt), current=current
        )

        # Same submission_id with different answers
        tampered_ans = copy.deepcopy(locked)
        tampered_ans["questions"][0]["answer"] = "B"
        self.assertBackupError(
            "receipt_conflict", mb.restore_backup, mb.dump_backup(tampered_ans), current=current
        )

        # Duplicate submission_id across history and active round
        dup_hist = demo_graded_round2()
        dup_hist["history"][0]["submission_id"] = dup_hist["submission_id"]
        self.assertBackupError("receipt_conflict", mb.dump_backup, dup_hist)

        # Downgrading locked round back to draft must pause
        self.assertBackupError(
            "state_conflict", mb.restore_backup, mb.dump_backup(demo_draft()), current=current
        )
        self.assertEqual(current, locked)

    def test_divergent_original_answer_pauses(self):
        doc = demo_draft()
        current = copy.deepcopy(doc)
        divergent = copy.deepcopy(doc)
        divergent["questions"][0]["answer"] = "C"
        self.assertBackupError(
            "answer_conflict", mb.restore_backup, mb.dump_backup(divergent), current=current
        )
        self.assertEqual(current, doc)

    def test_draft_leak_rejected_on_dump_and_restore(self):
        for field, value in (
            ("reference_answer", "B"),
            ("score", 2),
            ("feedback", "错了"),
            ("grading_basis", "simulated_rubric"),
        ):
            bad = demo_draft()
            bad["questions"][0][field] = value
            self.assertBackupError("draft_leak", mb.dump_backup, bad)

        bad_sub = demo_draft()
        bad_sub["submission_id"] = "R1-LEAK"
        self.assertBackupError("draft_leak", mb.dump_backup, bad_sub)

        raw = mb.dump_backup(demo_draft())[0].replace("hint_level: 0", "score: 2\nhint_level: 0", 1)
        self.assertBackupError("draft_leak", mb.restore_backup, [raw])

    def test_graded_multi_round_history_roundtrip(self):
        doc = demo_graded_round2()
        parts = mb.dump_backup(doc, max_questions_per_part=2)
        self.assertEqual(len(parts), 2)
        restored = mb.restore_backup(parts)
        self.assertEqual(restored["history"][0]["submission_id"], "R1-DEMO")
        self.assertEqual(restored["history"][0]["scores"], {"Q1": 0, "Q2": 3, "Q3": 5})
        self.assertEqual(restored["history"][0]["answers"]["Q1"], "A")
        self.assertEqual(restored["history"][0]["answers"]["Q3"], "总价=单价×数量\n100×4=400元")
        self.assertEqual(restored["questions"][0]["answer"], "B")
        self.assertEqual(restored["questions"][0]["score"], 2)

    def test_short_card_plain_text_no_table_no_answers(self):
        card = mb.format_short_card(demo_draft())
        self.assertIn("保存范围：chat_only", card)
        self.assertIn("会话：DEMO-MOBILE-01", card)
        self.assertIn("不含：原答、题干、选项及分数", card)
        self.assertNotIn("---", card)
        self.assertNotIn("|", card)
        self.assertNotIn("400元", card)
        self.assertNotIn("100×4", card)

    def test_cli_split_and_verify(self):
        script = str(ROOT / "scripts" / "mobile_backup.py")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = tmp_path / "full.txt"
            src.write_text(mb.dump_backup(demo_draft())[0], encoding="utf-8", newline="\n")
            out_dir = tmp_path / "parts"
            proc_split = subprocess.run(
                [sys.executable, "-B", script, "split", str(src), "--out-dir", str(out_dir), "--max-questions", "2"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc_split.returncode, 0, proc_split.stderr)
            part1, part2 = out_dir / "part-1-of-2.txt", out_dir / "part-2-of-2.txt"
            self.assertTrue(part1.is_file() and part2.is_file())

            # Refuses to overwrite existing output files.
            proc_overwrite = subprocess.run(
                [sys.executable, "-B", script, "split", str(src), "--out-dir", str(out_dir), "--max-questions", "2"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertNotEqual(proc_overwrite.returncode, 0)
            self.assertIn("file_exists", proc_overwrite.stderr)

            proc_ok = subprocess.run(
                [sys.executable, "-B", script, "verify", str(part2), str(part1)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
            self.assertIn("OK: verified 演示统计", proc_ok.stdout)

            proc_missing = subprocess.run(
                [sys.executable, "-B", script, "verify", str(part2), "--current", str(src)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertNotEqual(proc_missing.returncode, 0)
            self.assertIn("missing_part", proc_missing.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
