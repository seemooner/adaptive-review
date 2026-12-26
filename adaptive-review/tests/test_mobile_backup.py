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
            "hint_levels": {"Q1": 0, "Q2": 0, "Q3": 0},
            "answer_revealed": {"Q1": False, "Q2": False, "Q3": False},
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

    def test_graded_multipart_reimport_is_idempotent(self):
        doc = demo_graded_round2()
        parts = mb.dump_backup(doc, max_questions_per_part=2)
        self.assertEqual(len(parts), 2)
        first = mb.restore_backup([parts[1], parts[0]])
        second = mb.restore_backup([parts[0], parts[1]], current=copy.deepcopy(first))
        self.assertEqual(second["round"], first["round"])
        self.assertEqual(second["state"], first["state"])
        self.assertEqual(second["submission_id"], first["submission_id"])
        self.assertEqual(second["history"], first["history"])
        self.assertEqual(
            [q["score"] for q in second["questions"]],
            [q["score"] for q in first["questions"]],
        )
        # Re-importing the exact same restored snapshot stays identical.
        third = mb.restore_backup(parts, current=copy.deepcopy(second))
        self.assertEqual(third, second)

    def test_graded_score_tampering_and_state_downgrade_pause(self):
        graded = demo_graded_round2()
        current = copy.deepcopy(graded)

        # 1. Active graded round score tampering (identical receipt/submitted_at/answers)
        tampered_active = copy.deepcopy(graded)
        tampered_active["questions"][0]["score"] = 1
        self.assertBackupError(
            "score_conflict", mb.restore_backup, mb.dump_backup(tampered_active), current=current
        )
        self.assertEqual(current, graded)

        # 2. History round score tampering
        tampered_hist = copy.deepcopy(graded)
        tampered_hist["history"][0]["scores"]["Q1"] = 2
        self.assertBackupError(
            "score_conflict", mb.restore_backup, mb.dump_backup(tampered_hist), current=current
        )
        self.assertEqual(current, graded)

        # 3. History round max_score tampering (keep score <= max_score so it reaches conflict check)
        tampered_max = copy.deepcopy(graded)
        tampered_max["history"][0]["max_scores"]["Q1"] = 3
        self.assertBackupError(
            "score_conflict", mb.restore_backup, mb.dump_backup(tampered_max), current=current
        )

        # 4. Active graded round grading_basis tampering
        tampered_basis = copy.deepcopy(graded)
        tampered_basis["questions"][0]["grading_basis"] = "official_rubric"
        self.assertBackupError(
            "score_conflict", mb.restore_backup, mb.dump_backup(tampered_basis), current=current
        )

        # 5. graded -> pending state downgrade (same receipt/submitted_at/answers)
        downgraded_pending = copy.deepcopy(graded)
        downgraded_pending["state"] = "pending"
        for q in downgraded_pending["questions"]:
            for k in ("status", "score", "max_score", "grading_basis"):
                q.pop(k, None)
        self.assertBackupError(
            "state_conflict", mb.restore_backup, mb.dump_backup(downgraded_pending), current=current
        )
        self.assertEqual(current, graded)

        # 6. archived -> graded state downgrade
        archived = copy.deepcopy(graded)
        archived["state"] = "archived"
        self.assertBackupError(
            "state_conflict", mb.restore_backup, mb.dump_backup(graded), current=archived
        )

        # 7. Omitting a locked/graded round
        r1_only = demo_draft()
        r1_only["round"] = 1
        r1_only["state"] = "graded"
        r1_only["submission_id"] = "R1-DEMO"
        r1_only["submitted_at"] = "2026-12-23T12:00:00Z"
        for q, sc in zip(r1_only["questions"], (0, 3, 5)):
            q.update(status="submitted", score=sc, max_score=q["points"], grading_basis="simulated_rubric")
        self.assertBackupError(
            "state_conflict", mb.restore_backup, mb.dump_backup(r1_only), current=current
        )
        r2_no_hist = copy.deepcopy(graded)
        r2_no_hist["history"] = []
        self.assertBackupError(
            "state_conflict", mb.restore_backup, mb.dump_backup(r2_no_hist), current=current
        )

        # 8. Locked-round hint_level / answer_revealed rollback
        revealed_cur = copy.deepcopy(graded)
        revealed_cur["questions"][0]["hint_level"] = 4
        revealed_cur["questions"][0]["answer_revealed"] = True
        self.assertBackupError(
            "state_conflict", mb.restore_backup, mb.dump_backup(graded), current=revealed_cur
        )
        hinted_cur = copy.deepcopy(graded)
        hinted_cur["questions"][0]["hint_level"] = 2
        self.assertBackupError(
            "state_conflict", mb.restore_backup, mb.dump_backup(graded), current=hinted_cur
        )

        # 9. Valid transitions still pass
        # 9a. pending -> graded upgrade with identical receipt/submitted_at/answers
        r2_pending = copy.deepcopy(downgraded_pending)
        restored_up = mb.restore_backup(mb.dump_backup(graded), current=r2_pending)
        self.assertEqual(restored_up["state"], "graded")
        # 9b. Idempotent graded replay
        restored_same = mb.restore_backup(mb.dump_backup(graded), current=current)
        self.assertEqual(restored_same["state"], "graded")
        # 9c. Advancing Round 1 archived/graded -> Round 2 with matching Round 1 in history
        r1_archived = copy.deepcopy(r1_only)
        r1_archived["state"] = "archived"
        r1_archived["questions"][2]["answer"] = "总价=单价×数量\n100×4=400元"
        graded_arch_hist = copy.deepcopy(graded)
        graded_arch_hist["history"][0]["state"] = "archived"
        restored_adv = mb.restore_backup(mb.dump_backup(graded_arch_hist), current=r1_archived)
        self.assertEqual(restored_adv["round"], 2)
        restored_adv2 = mb.restore_backup(mb.dump_backup(graded), current=r1_only | {"questions": r1_archived["questions"]})
        self.assertEqual(restored_adv2["round"], 2)

    def test_history_and_cross_round_protection_matrix(self):
        base = demo_graded_round2()
        base["history"][0]["state"] = "archived"
        base["history"][0]["hint_levels"] = {"Q1": 4, "Q2": 2, "Q3": 0}
        base["history"][0]["answer_revealed"] = {"Q1": True, "Q2": False, "Q3": False}
        current = copy.deepcopy(base)

        def assert_blocked(code: str, mut_doc: dict, cur: dict | None = None):
            target_cur = copy.deepcopy(cur if cur is not None else current)
            snapshot = copy.deepcopy(target_cur)
            self.assertBackupError(code, mb.restore_backup, mb.dump_backup(mut_doc), current=target_cur)
            self.assertEqual(target_cur, snapshot)

        # 1. Active round score, synchronized points+max_score, grading_basis tampering
        t = copy.deepcopy(base)
        t["questions"][0]["score"] = 1
        assert_blocked("score_conflict", t)

        t = copy.deepcopy(base)
        t["questions"][0]["points"] = 3
        t["questions"][0]["max_score"] = 3
        assert_blocked("score_conflict", t)

        t = copy.deepcopy(base)
        t["questions"][0]["grading_basis"] = "official_rubric"
        assert_blocked("score_conflict", t)

        # 2. History round score, max_score, grading_basis tampering
        t = copy.deepcopy(base)
        t["history"][0]["scores"]["Q1"] = 2
        assert_blocked("score_conflict", t)

        t = copy.deepcopy(base)
        t["history"][0]["max_scores"]["Q1"] = 3
        assert_blocked("score_conflict", t)

        t = copy.deepcopy(base)
        t["history"][0]["grading_bases"]["Q1"] = "official_rubric"
        assert_blocked("score_conflict", t)

        # 3. History round graded->pending and archived->graded downgrades
        t = copy.deepcopy(base)
        t["history"][0]["state"] = "pending"
        for k in ("scores", "max_scores", "grading_bases"):
            t["history"][0].pop(k, None)
        t["history"][0]["statuses"] = {"Q1": "pending", "Q2": "pending", "Q3": "pending"}
        assert_blocked("state_conflict", t)

        t = copy.deepcopy(base)
        t["history"][0]["state"] = "graded"
        assert_blocked("state_conflict", t)

        # 4. History round hint_level and answer_revealed rollback
        t = copy.deepcopy(base)
        t["history"][0]["hint_levels"]["Q2"] = 1
        assert_blocked("state_conflict", t)

        t = copy.deepcopy(base)
        t["history"][0]["hint_levels"]["Q1"] = 0
        t["history"][0]["answer_revealed"]["Q1"] = False
        assert_blocked("state_conflict", t)

        # 5. Deleting history protected fields (grading_bases, statuses, hint_levels, answer_revealed)
        t = copy.deepcopy(base)
        t["history"][0].pop("grading_bases", None)
        assert_blocked("score_conflict", t)

        t = copy.deepcopy(base)
        t["history"][0].pop("statuses", None)
        assert_blocked("score_conflict", t)

        t = copy.deepcopy(base)
        t["history"][0].pop("hint_levels", None)
        assert_blocked("state_conflict", t)

        t = copy.deepcopy(base)
        t["history"][0].pop("answer_revealed", None)
        assert_blocked("state_conflict", t)

        # 6. Active round -> history transition tampering / deletion / state downgrade
        r1_active = demo_draft()
        r1_active["round"] = 1
        r1_active["state"] = "archived"
        r1_active["submission_id"] = "R1-DEMO"
        r1_active["submitted_at"] = "2026-12-23T12:00:00Z"
        r1_active["questions"][0].update(hint_level=4, answer_revealed=True)
        r1_active["questions"][1].update(hint_level=2, answer_revealed=False)
        r1_active["questions"][2]["answer"] = "总价=单价×数量\n100×4=400元"
        for q, sc in zip(r1_active["questions"], (0, 3, 5)):
            q.update(status="submitted", score=sc, max_score=q["points"], grading_basis="simulated_rubric")

        # Tamper grading_basis during active->history transition
        t = copy.deepcopy(base)
        t["history"][0]["grading_bases"]["Q1"] = "official_rubric"
        assert_blocked("score_conflict", t, cur=r1_active)

        # Delete grading_basis during active->history transition
        t = copy.deepcopy(base)
        t["history"][0].pop("grading_bases", None)
        assert_blocked("score_conflict", t, cur=r1_active)

        # Roll back / delete hint_level & answer_revealed during active->history transition
        t = copy.deepcopy(base)
        t["history"][0]["hint_levels"]["Q1"] = 0
        t["history"][0]["answer_revealed"]["Q1"] = False
        assert_blocked("state_conflict", t, cur=r1_active)

        t = copy.deepcopy(base)
        t["history"][0].pop("hint_levels", None)
        assert_blocked("state_conflict", t, cur=r1_active)

        # Downgrade archived active R1 -> graded history R1 during transition
        t = copy.deepcopy(base)
        t["history"][0]["state"] = "graded"
        assert_blocked("state_conflict", t, cur=r1_active)

        # 7. Valid cross-round archiving transitions pass
        ok_arch = mb.restore_backup(mb.dump_backup(base), current=r1_active)
        self.assertEqual(ok_arch["history"][0]["state"], "archived")
        self.assertEqual(ok_arch["history"][0]["hint_levels"]["Q1"], 4)
        self.assertTrue(ok_arch["history"][0]["answer_revealed"]["Q1"])

        r1_graded = copy.deepcopy(r1_active)
        r1_graded["state"] = "graded"
        ok_promote = mb.restore_backup(mb.dump_backup(base), current=r1_graded)
        self.assertEqual(ok_promote["history"][0]["state"], "archived")

        r2_hist_graded = copy.deepcopy(base)
        r2_hist_graded["history"][0]["state"] = "graded"
        ok_keep = mb.restore_backup(mb.dump_backup(r2_hist_graded), current=r1_graded)
        self.assertEqual(ok_keep["history"][0]["state"], "graded")

        # 8. Legacy compatibility: legacy current (missing optional history fields) can upgrade
        legacy = copy.deepcopy(base)
        for k in ("state", "grading_bases", "hint_levels", "answer_revealed"):
            legacy["history"][0].pop(k, None)
        ok_upgrade = mb.restore_backup(mb.dump_backup(base), current=legacy)
        self.assertEqual(ok_upgrade["history"][0]["state"], "archived")
        self.assertEqual(ok_upgrade["history"][0]["grading_bases"]["Q1"], "simulated_rubric")
        # Richer current must reject stripped legacy incoming (state dropped from archived -> inferred graded)
        assert_blocked("state_conflict", legacy, cur=base)

    def test_history_maps_cannot_discard_unknown_question_data(self):
        for field in ("statuses", "scores", "max_scores", "hint_levels", "answer_revealed", "grading_bases"):
            for bad in (["Q1"], {"unknown": 1}):
                with self.subTest(field=field, bad=bad):
                    doc = demo_graded_round2()
                    doc["history"][0][field] = bad
                    before = copy.deepcopy(doc)
                    self.assertBackupError("invalid_format", mb.dump_backup, doc)
                    self.assertEqual(doc, before)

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
