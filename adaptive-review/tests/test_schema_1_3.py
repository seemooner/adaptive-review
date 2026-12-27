"""Tests for Schema 1.3 dual-version reader/writer, migration, revisions, and 1.3 interop."""
import copy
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
import evidence as ev  # noqa: E402
import export_progress as ep  # noqa: E402
import merge_progress as mp  # noqa: E402
import migrate_progress as mig  # noqa: E402
import mobile_backup as mb  # noqa: E402
from test_mobile_backup import demo_draft, demo_graded_round2  # noqa: E402
from test_progress import sample  # noqa: E402
from validate_progress import SCHEMA_1_3, V_1_3, load, save, validate  # noqa: E402


def sample_1_3():
    d = sample()
    d["quiz"]["questions"].append(dict(d["quiz"]["questions"][0], id="q2", prompt="变式"))
    d["quiz"]["question_order"].append("q2")
    d["attempts"] = [
        dict(
            id="a1",
            question_id="q",
            round=1,
            status="submitted",
            original_answer="1000 g",
            hint_level=0,
            answer_revealed=False,
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-10-01T01:00:00Z",
        ),
        dict(
            id="a2",
            question_id="q2",
            round=1,
            status="submitted",
            original_answer="2 kg",
            hint_level=0,
            answer_revealed=False,
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-10-02T01:00:00Z",
            delayed_variant=True,
        ),
    ]
    d["quiz"].update(state="graded", current_round=1, submission_id="sub-13")
    d13 = mig.migrate_1_2_to_1_3(d)
    for a in d13["attempts"]:
        a["eval_source"] = "deterministic"
        a["grading_status"] = "verified"
    d13["topics"][0].update(
        mastery="mastered",
        evidence_attempt_ids=["a1", "a2"],
        independent_success_count=2,
        delayed_success_count=1,
        last_independent_success_at="2026-10-02T01:00:00+00:00",
        last_delayed_test_at="2026-10-02T01:00:00+00:00",
    )
    return validate(d13)


def _rev(rev_id, aid, supersedes, score, max_score=1, source="deterministic", status="verified", reason="复核", at="2026-10-03T08:00:00Z"):
    return {
        "revision_id": rev_id,
        "attempt_id": aid,
        "supersedes": supersedes,
        "rubric_version": "r-v1",
        "grading_basis": "simulated_rubric",
        "eval_source": source,
        "grading_status": status,
        "score": score,
        "max_score": max_score,
        "reason": reason,
        "recorded_at": at,
    }


class Schema13Tests(unittest.TestCase):
    def test_schema_validity_and_strict_version_isolation(self):
        V_1_3.check_schema(SCHEMA_1_3)

        # 1.2 rejects 1.3-only fields
        d12 = sample()
        d12["attempts"][0]["exposure_phase"] = "none"
        self.assertRaises(ValueError, validate, d12)

        d12_rev = sample()
        d12_rev["grading_revisions"] = []
        self.assertRaises(ValueError, validate, d12_rev)

        # 1.3 allows unbinding hint_level == 4 from answer_revealed
        d13_unbound = mig.migrate_1_2_to_1_3(sample())
        d13_unbound["attempts"][0]["hint_level"] = 4
        d13_unbound["attempts"][0]["answer_revealed"] = False
        validate(d13_unbound)

        # 1.3 rejects bad enums and draft with eval_source
        bad_enum = sample_1_3()
        bad_enum["attempts"][0]["exposure_phase"] = "later"
        self.assertRaises(ValueError, validate, bad_enum)

        draft13 = mig.migrate_1_2_to_1_3(sample())
        bad_draft = deepcopy(draft13)
        bad_draft["attempts"][0]["eval_source"] = "model_single"
        self.assertRaises(ValueError, validate, bad_draft)
        bad_draft2 = deepcopy(draft13)
        bad_draft2["attempts"][0]["grading_status"] = "verified"
        self.assertRaises(ValueError, validate, bad_draft2)

    def test_migrate_1_2_to_1_3_and_cli_readback(self):
        d12 = sample()
        d12["attempts"][0].update(
            status="submitted",
            hint_level=4,
            answer_revealed=True,
            score=1,
            max_score=1,
            grading_basis="official_rubric",
            submitted_at="2026-10-01T01:00:00Z",
        )
        d12["corrections"] = [
            {"attempt_id": "a", "reason": "历史备注", "impact": "保留", "at": "2026-10-01T02:00:00Z"}
        ]
        d12["legacy_notes"] = ["旧说明"]
        before = deepcopy(d12)

        d13 = mig.migrate_1_2_to_1_3(d12)
        self.assertEqual(d12, before)  # original untouched
        self.assertEqual(d13["schema_version"], "1.3")
        self.assertEqual(d13["corrections"], before["corrections"])
        self.assertEqual(d13["legacy_notes"], ["旧说明"])
        self.assertEqual(d13["grading_revisions"], [])
        att = d13["attempts"][0]
        self.assertEqual(att["eval_source"], "legacy_unknown")
        self.assertEqual(att["grading_status"], "provisional")  # never auto-verified
        self.assertEqual(att["exposure_phase"], "unknown")

        with tempfile.TemporaryDirectory() as tmp:
            old_p = Path(tmp) / "old.json"
            new_p = Path(tmp) / "new.json"
            bad_p = Path(tmp) / "bad.json"
            save(d12, old_p)
            proc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts/migrate_progress.py"), str(old_p), str(new_p)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(load(old_p), d12)
            self.assertEqual(load(new_p), d13)

            # Invalid target fails closed without writing output
            proc_bad = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts/migrate_progress.py"), str(old_p), str(bad_p), "--to", "1.2"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertNotEqual(proc_bad.returncode, 0)
            self.assertFalse(bad_p.exists())

    def test_scenario_01_post_submit_vs_pre_submit_exposure(self):
        d13 = mig.migrate_1_2_to_1_3(sample())
        d13["quiz"].update(state="graded", current_round=2, submission_id="sub-r2")
        d13["attempts"] = [
            dict(
                id="a_r1",
                question_id="q",
                round=1,
                status="submitted",
                original_answer="1000",
                hint_level=0,
                answer_revealed=True,
                score=1,
                max_score=1,
                grading_basis="simulated_rubric",
                eval_source="deterministic",
                grading_status="verified",
                exposure_phase="post_submit",
                submitted_at="2026-10-01T01:00:00Z",
            ),
            dict(
                id="a_r2",
                question_id="q",
                round=2,
                status="retested",
                original_answer="1000",
                hint_level=0,
                answer_revealed=False,
                score=1,
                max_score=1,
                grading_basis="simulated_rubric",
                eval_source="deterministic",
                grading_status="verified",
                exposure_phase="none",
                submitted_at="2026-10-03T01:00:00Z",
                delayed_variant=True,
            ),
        ]
        d13["topics"][0].update(
            mastery="proficient",
            evidence_attempt_ids=["a_r1", "a_r2"],
            independent_success_count=1,
            delayed_success_count=0,
        )
        validate(d13)

        # Round 2 retry cannot promote to mastered
        bad_mastered = deepcopy(d13)
        bad_mastered["topics"][0]["mastery"] = "mastered"
        self.assertRaises(ValueError, validate, bad_mastered)

        # pre_submit blocks even round 1
        pre = deepcopy(d13)
        pre["attempts"][0]["exposure_phase"] = "pre_submit"
        pre["topics"][0]["independent_success_count"] = 0
        self.assertRaises(ValueError, validate, pre)

    def test_scenario_02_superseded_revision_downgrades_mastered(self):
        left = sample_1_3()
        left["attempts"][1].update(eval_source="model_audited", grading_status="verified")
        left["grading_revisions"] = [
            _rev("rev-a1-1", "a1", None, 1, source="deterministic", status="verified", reason="初评", at="2026-10-01T01:01:00Z"),
            _rev("rev-a2-1", "a2", None, 1, source="model_audited", status="verified", reason="初评满分", at="2026-10-02T01:01:00Z"),
        ]
        validate(left)

        right = deepcopy(left)
        right["grading_revisions"].append(
            _rev("rev-a2-2", "a2", "rev-a2-1", 0, source="human_verified", status="verified", reason="复核扣分", at="2026-10-03T08:00:00Z")
        )
        right["attempts"][1].update(score=0, eval_source="human_verified", grading_status="verified")
        # Note: even if right's topic snapshot hasn't recomputed yet, merge downgrades cleanly
        right["topics"][0].update(
            mastery="proficient",
            evidence_attempt_ids=["a1"],
            independent_success_count=1,
            delayed_success_count=0,
            last_independent_success_at="2026-10-01T01:00:00+00:00",
            last_delayed_test_at=None,
        )
        validate(right)

        merged = mp.merge(left, right)
        self.assertEqual([r["revision_id"] for r in merged["grading_revisions"]], ["rev-a1-1", "rev-a2-1", "rev-a2-2"])
        a2 = next(a for a in merged["attempts"] if a["id"] == "a2")
        self.assertEqual(a2["score"], 0)
        self.assertEqual(a2["eval_source"], "human_verified")
        t = merged["topics"][0]
        self.assertEqual(t["mastery"], "proficient")
        self.assertEqual(t["independent_success_count"], 1)
        self.assertEqual(t["delayed_success_count"], 0)
        self.assertIsNone(t["last_delayed_test_at"])

        # Mismatched attempt snapshot vs active revision tail rejected
        mismatch = deepcopy(right)
        mismatch["attempts"][1]["score"] = 1
        self.assertRaises(ValueError, validate, mismatch)

    def test_scenario_03_nocode_provisional_ceiling_and_preserves_mastered(self):
        # Alone, model_single + provisional cannot validate proficient/mastered
        solo = sample_1_3()
        solo["attempts"] = [solo["attempts"][0]]
        solo["quiz"]["questions"] = [solo["quiz"]["questions"][0]]
        solo["quiz"]["question_order"] = ["q"]
        solo["attempts"][0].update(eval_source="model_single", grading_status="provisional")
        solo["topics"][0].update(
            mastery="proficient",
            evidence_attempt_ids=["a1"],
            independent_success_count=0,
            delayed_success_count=0,
            last_independent_success_at=None,
            last_delayed_test_at=None,
        )
        self.assertRaises(ValueError, validate, solo)
        solo["topics"][0]["mastery"] = "developing"
        validate(solo)

        # Adding a mobile provisional attempt (separate mobile quiz) preserves existing mastered course state
        left = sample_1_3()
        right = deepcopy(left)
        right["quiz_history"].append(
            dict(
                id="z-mobile",
                revision=1,
                feedback_mode="formal",
                state="graded",
                current_round=1,
                submission_id="sub-mob",
                question_order=["q3"],
                questions=[dict(right["quiz"]["questions"][0], id="q3", prompt="手机暂评题")],
            )
        )
        right["attempts"].append(
            dict(
                id="a3_mobile",
                question_id="q3",
                round=1,
                status="submitted",
                original_answer="答",
                hint_level=0,
                answer_revealed=False,
                score=1,
                max_score=1,
                grading_basis="simulated_rubric",
                eval_source="model_single",
                grading_status="provisional",
                exposure_phase="none",
                delayed_variant=True,
                submitted_at="2026-10-03T01:00:00Z",
            )
        )
        merged = mp.merge(left, right)
        self.assertEqual(merged["topics"][0]["mastery"], "mastered")
        self.assertEqual(merged["topics"][0]["independent_success_count"], 2)
        self.assertEqual(len(merged["attempts"]), 3)

        # Disputed attempt inside evidence_attempt_ids is rejected
        disp = sample_1_3()
        disp["attempts"][0]["grading_status"] = "disputed"
        self.assertRaises(ValueError, validate, disp)

    def test_scenario_04_revision_conflicts_and_bad_topology(self):
        base = sample_1_3()
        base["grading_revisions"] = [
            _rev("rev-a1-1", "a1", None, 1, source="model_single", status="provisional", reason="初评", at="2026-10-01T01:00:00Z"),
        ]
        base["attempts"][0].update(eval_source="model_single", grading_status="provisional")
        base["topics"][0].update(
            mastery="proficient",
            evidence_attempt_ids=["a2"],
            independent_success_count=1,
            delayed_success_count=0,
            last_independent_success_at="2026-10-02T01:00:00+00:00",
            last_delayed_test_at=None,
        )
        validate(base)

        # Fork: two revisions share supersedes='rev-a1-1'
        left = deepcopy(base)
        left["grading_revisions"].append(_rev("rev-left", "a1", "rev-a1-1", 0, source="human_verified", at="2026-10-02T09:00:00Z"))
        left["attempts"][0].update(score=0, eval_source="human_verified", grading_status="verified")
        right = deepcopy(base)
        right["grading_revisions"].append(_rev("rev-right", "a1", "rev-a1-1", 1, source="deterministic", at="2026-10-02T10:00:00Z"))
        right["attempts"][0].update(score=1, eval_source="deterministic", grading_status="verified")
        plan_fork = mp.plan_merge(left, right)
        self.assertIsNone(plan_fork["merged"])
        self.assertIn("revision_conflict", {c["code"] for c in plan_fork["conflicts"]})

        # Same revision_id with different content
        dup_l = deepcopy(base)
        dup_r = deepcopy(base)
        dup_r["grading_revisions"][0]["reason"] = "被篡改理由"
        plan_dup = mp.plan_merge(dup_l, dup_r)
        self.assertIsNone(plan_dup["merged"])
        self.assertIn("revision_conflict", {c["code"] for c in plan_dup["conflicts"]})

        # Bad topology checks on resolve_grading_revisions
        atts = {a["id"]: a for a in base["attempts"]}
        self.assertRaises(ValueError, ev.resolve_grading_revisions, [_rev("r1", "a1", "r1", 1)], atts)
        self.assertRaises(ValueError, ev.resolve_grading_revisions, [_rev("r1", "a1", "missing", 1)], atts)
        self.assertRaises(
            ValueError,
            ev.resolve_grading_revisions,
            [_rev("r1", "a1", None, 1), _rev("r2", "a2", "r1", 1)],
            atts,
        )
        self.assertRaises(
            ValueError,
            ev.resolve_grading_revisions,
            [_rev("r1", "a1", None, 1), _rev("r2", "a1", None, 1)],
            atts,
        )
        self.assertRaises(
            ValueError,
            ev.resolve_grading_revisions,
            [_rev("r0", "a1", None, 1), _rev("r1", "a1", "r2", 1), _rev("r2", "a1", "r1", 1)],
            atts,
        )

    def test_mobile_backup_1_3_interop_and_guards(self):
        # Default FORMAT remains 1.2
        self.assertEqual(mb.FORMAT, "adaptive-review-mobile-text-1.2")

        # 1.3 graded roundtrip with out-of-order multipart & unbound hint_level=4
        g13 = demo_graded_round2()
        g13["format"] = mb.FORMAT_1_3
        g13["questions"][0].update(
            hint_level=4,
            answer_revealed=False,
            eval_source="deterministic",
            grading_status="verified",
            exposure_phase="post_submit",
        )
        g13["history"][0]["eval_sources"] = {"Q1": "model_single", "Q2": "deterministic"}
        g13["history"][0]["grading_statuses"] = {"Q1": "provisional", "Q2": "verified"}
        g13["history"][0]["exposure_phases"] = {"Q1": "none", "Q2": "post_submit"}
        parts = mb.dump_backup(g13, max_questions_per_part=2)
        self.assertIn(f"format: {mb.FORMAT_1_3}", parts[0])
        self.assertIn("续学卡 1.3（仅定位）", mb.format_short_card(g13))
        self.assertIn("续学卡 1.2（仅定位）", mb.format_short_card(demo_draft()))

        restored = mb.restore_backup([parts[1], parts[0]])
        self.assertEqual(restored["format"], mb.FORMAT_1_3)
        self.assertEqual(restored["questions"][0]["eval_source"], "deterministic")
        self.assertEqual(restored["questions"][0]["exposure_phase"], "post_submit")
        self.assertEqual(restored["history"][0]["grading_statuses"]["Q2"], "verified")

        # 1.2 -> 1.3 restore upgrade succeeds
        g12 = demo_graded_round2()
        g13_from_12 = copy.deepcopy(g12)
        g13_from_12["format"] = mb.FORMAT_1_3
        mb.restore_backup(mb.dump_backup(g13_from_12), current=g12)

        # 1.3 (with 1.3 fields) -> 1.2 raises format_downgrade
        with self.assertRaises(mb.BackupConflictError) as ctx:
            mb.restore_backup(mb.dump_backup(g12), current=restored)
        self.assertEqual(ctx.exception.code, "format_downgrade")

        # verified -> provisional downgrade on locked graded round blocked
        downgraded = copy.deepcopy(restored)
        downgraded["questions"][0]["grading_status"] = "provisional"
        with self.assertRaises(mb.BackupConflictError) as ctx:
            mb.restore_backup(mb.dump_backup(downgraded), current=restored)
        self.assertEqual(ctx.exception.code, "state_conflict")

        # 1.3 draft rejects eval_source / verified status / heavy keys
        d13 = demo_draft()
        d13["format"] = mb.FORMAT_1_3
        d13_leak = copy.deepcopy(d13)
        d13_leak["questions"][0]["eval_source"] = "model_single"
        with self.assertRaises(mb.BackupConflictError) as ctx:
            mb.dump_backup(d13_leak)
        self.assertEqual(ctx.exception.code, "draft_leak")

        d13_heavy = copy.deepcopy(d13)
        d13_heavy["questions"][0]["rubric"] = {"points": []}
        with self.assertRaises(mb.BackupConflictError) as ctx:
            mb.dump_backup(d13_heavy)
        self.assertEqual(ctx.exception.code, "invalid_format")

        # 1.2 rejects 1.3 fields
        d12_bad = demo_draft()
        d12_bad["questions"][0]["exposure_phase"] = "none"
        with self.assertRaises(mb.BackupConflictError) as ctx:
            mb.dump_backup(d12_bad)
        self.assertEqual(ctx.exception.code, "invalid_format")

        # 1.3 history map subset checks reject ghost question keys
        bad_hist_map = copy.deepcopy(g13)
        bad_hist_map["history"][0]["eval_sources"]["GHOST"] = "deterministic"
        with self.assertRaises(mb.BackupConflictError) as ctx:
            mb.dump_backup(bad_hist_map)
        self.assertEqual(ctx.exception.code, "invalid_format")

        # Bridge 1.3 mobile backup to 1.3 progress archive with summary gap note
        bridged = cs.mobile_backup_to_progress(restored)
        self.assertEqual(bridged["schema_version"], "1.3")
        self.assertTrue(any("短行回执 1.3 摘要" in n for n in bridged.get("legacy_notes", [])))
        validate(bridged)

    def test_convert_sheet_into_1_3_course_and_export_scan(self):
        base = sample_1_3()
        snap = {
            "format": "adaptive-ui-1.2",
            "data": {
                "kind": "answer-sheet",
                "id": "quiz-13-new",
                "revision": 1,
                "title": "新卷",
                "target": 2,
                "rules": "规则",
                "items": [{"id": "q-new", "text": "计算", "chapter": "示例知识节点（请替换为实际考点）", "points": 2}],
            },
            "answers": {"q0": "过程=2"},
            "history": [{"round": 1, "receipt": {"id": "sub-new", "at": "2026-10-04T00:00:00Z"}, "answers": {"q0": "过程=2"}}],
            "round": 1,
            "current": 0,
            "fold": [],
            "star": [],
            "order": [0],
            "filters": ["全部", "全部章节", "全部题型"],
            "state": "pending",
            "receipt": {"id": "sub-new", "at": "2026-10-04T00:00:00Z"},
        }
        plan1 = cs.plan_import_into_course(snap, base)
        self.assertEqual(plan1["conflicts"], [])
        merged = plan1["merged"]
        new_att = next(a for a in merged["attempts"] if a["question_id"] == "q-new")
        self.assertIsNone(new_att["eval_source"])
        self.assertEqual(new_att["grading_status"], "ungraded")
        self.assertEqual(new_att["exposure_phase"], "none")
        plan2 = cs.plan_import_into_course(snap, merged)
        self.assertEqual(plan2["conflicts"], [])
        self.assertEqual(plan2["added"]["attempts"], [])

        # Privacy & leak scan covers grading_revisions[].reason without echoing raw text
        secret = "alice@example.com"
        d_exp = sample_1_3()
        d_exp["grading_revisions"] = [
            _rev("r1", "a1", None, 1, reason=f"联系 {secret} 复核")
        ]
        findings = ep.scan_privacy_and_leaks(d_exp)
        self.assertEqual(findings, [{"path": "grading_revisions[0].reason", "category": "email"}])
        formatted = ep._format_findings(findings)
        self.assertNotIn(secret, formatted)

        with tempfile.TemporaryDirectory() as tmp:
            in_p = Path(tmp) / "in13.json"
            out_p = Path(tmp) / "out13.json"
            save(d_exp, in_p)
            proc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts/export_progress.py"), str(in_p), str(out_p), "--reviewed"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertNotIn(secret, proc.stdout)
            self.assertEqual(load(out_p), d_exp)


if __name__ == "__main__":
    unittest.main(verbosity=2)
