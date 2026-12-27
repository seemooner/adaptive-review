"""PR 12 regression cases using synthetic progress and private rules."""
import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import grade_engine as ge
import merge_progress as mp
import mobile_backup as mb
from test_schema_1_3 import sample_1_3, _rev, validate, demo_graded_round2


def numeric(**rule):
    return dict(id="q", type="numeric", points=1, rule=rule)


class IntegrityTests(unittest.TestCase):
    def test_exposure_and_trust_across_adapters(self):
        for fields in [dict(answer_revealed=True, exposure_phase="none"),
                       dict(eval_source="model_single", grading_status="verified"),
                       dict(eval_source="self_reported", grading_status="verified"),
                       dict(eval_source="legacy_unknown", grading_status="verified")]:
            with self.subTest(fields=fields):
                d = sample_1_3()
                d["attempts"][1].update(fields)
                with self.assertRaises(ValueError):
                    validate(d)
                mobile = demo_graded_round2()
                mobile["format"] = mb.FORMAT_1_3
                prior = deepcopy(mobile)
                mobile["questions"][0].update(fields)
                with self.assertRaises(mb.BackupConflictError):
                    mb.dump_backup(mobile)
                for key, value in fields.items():
                    name = key if key == "answer_revealed" else key + ("es" if key == "grading_status" else "s")
                    prior["history"][0].setdefault(name, {})["Q1"] = value
                with self.assertRaises(mb.BackupConflictError):
                    mb.dump_backup(prior)

    def test_reject_untrusted_historical_revision(self):
        d = sample_1_3()
        d["grading_revisions"] = [_rev("old", "a1", None, 1, source="model_single"),
                                  _rev("new", "a1", "old", 1)]
        with self.assertRaises(ValueError):
            validate(d)

    def test_source_only_does_not_settle_mastery(self):
        a = sample_1_3()
        a["topics"][0]["mastery"] = "developing"
        a["grading_revisions"] = [_rev("root", "a1", None, 1)]
        b = deepcopy(a)
        b["topics"][0]["mastery"] = "mastered"
        b["grading_revisions"].append(_rev("source", "a1", "root", 1, source="human_verified"))
        b["attempts"][0]["eval_source"] = "human_verified"
        for x, y in [(a, b), (b, a)]:
            self.assertIn("mastery_conflict", [c["code"] for c in mp.plan_merge(x, y)["conflicts"]])

    def test_unresolved_dispute_blocks_only_promotion(self):
        left = sample_1_3()
        right = deepcopy(left)
        left["attempts"][1].update(grading_status="disputed", delayed_variant=False, score=0)
        left["topics"][0].update(mastery="proficient", evidence_attempt_ids=["a1"],
                                 independent_success_count=1, delayed_success_count=0,
                                 last_independent_success_at=left["attempts"][0]["submitted_at"],
                                 last_delayed_test_at=None)
        right["quiz"].update(current_round=2, submission_id="sub-r2")
        right["attempts"] = deepcopy(left["attempts"]) + [
            dict(a, id="new-" + a["id"], round=2, status="retested", submitted_at="2026-10-04T01:00:00Z")
            for a in right["attempts"]]
        right["topics"][0].update(evidence_attempt_ids=["a1", "new-a2"],
                                  last_independent_success_at="2026-10-04T01:00:00Z",
                                  last_delayed_test_at="2026-10-04T01:00:00Z")
        for a, b in [(left, right), (right, left)]:
            merged = mp.merge(a, b)
            self.assertEqual(merged["topics"][0]["mastery"], "proficient")
            self.assertEqual(len(merged["attempts"]), 4)
        left["attempts"][1]["grading_status"] = right["attempts"][1]["grading_status"] = "verified"
        self.assertEqual(mp.merge(left, right)["topics"][0]["mastery"], "mastered")


class EngineTests(unittest.TestCase):
    def test_revision_identity(self):
        attempt = sample_1_3()["attempts"][0]
        result = ge.grade_question(numeric(expected=1), "1")
        for change in (dict(question_id="q2"), dict(max_score=2), dict(eval_source="model_single"),
                       dict(grading_status="provisional"), dict(score=True), dict(score=2)):
            with self.subTest(change=change), self.assertRaises(ge.GradingContractError):
                ge.build_grading_revision(attempt, dict(result, **change), revision_id="r", supersedes=None,
                                          rubric_version="v1", recorded_at="2026-10-03T08:00:00Z")

    def test_frozen_quiz_and_revision_version(self):
        d = sample_1_3()
        d["quiz"]["rubric_version"] = "v1"
        rubric = dict(quiz_id=d["quiz"]["id"], quiz_revision=d["quiz"]["revision"],
                      rubric_version="v1", questions=[numeric(expected=1, unit="kg")])
        result = ge.grade_quiz(rubric, {"q": "1000 g"})["results"][0]
        args = dict(revision_id="r", supersedes=None, rubric_version="v1",
                    recorded_at="2026-10-03T08:00:00Z", quiz=d["quiz"])
        revision = ge.build_grading_revision(d["attempts"][0], result, **args)
        d["grading_revisions"] = [revision]
        validate(d)
        for change in (dict(quiz_id="other"), dict(quiz_revision=7), dict(rubric_version="v2")):
            with self.assertRaises(ge.GradingContractError):
                ge.build_grading_revision(d["attempts"][0], dict(result, **change), **args)
        revision["rubric_version"] = "other"
        with self.assertRaises(ValueError):
            validate(d)

    def test_numeric_bounds_and_pending_total(self):
        for raw in ("1e1000000 m", "1e-10000000 m", "1e100 m", "1x10^1000000 m"):
            q = numeric(expected=0, unit="m", rounding_decimals=2, round_before_compare=True)
            quiz = dict(quiz_id="z", quiz_revision=1, rubric_version="v", questions=[q, dict(q, id="b")])
            with self.subTest(raw=raw):
                result = ge.grade_quiz(quiz, {"q": raw, "b": "0 m"})
                self.assertIsNone(result["final_total_score"])
                self.assertEqual(result["unresolved_question_ids"], ["q"])
                self.assertEqual(result["confirmed_score"], 1)

    def test_declared_unit_precision(self):
        q = numeric(expected=100, unit="cm", abs_tol=1)
        for raw, score in [("150 cm", 0), ("1.01 m", 1), ("1.011 m", 0)]:
            self.assertEqual(ge.grade_question(q, raw)["score"], score)
        q = numeric(expected=100, unit="cm", rounding_decimals=0, round_before_compare=True)
        self.assertEqual(ge.grade_question(q, "1.02 m")["score"], 0)
        self.assertEqual(ge.grade_question(q, "1.004 m")["score"], 1)
        self.assertEqual(ge.grade_question(numeric(expected=0, unit="°C", rel_tol="0.1"), "274 K")["score"], 0)

    def test_cli_does_not_echo_bad_answer_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            rules, answers = Path(tmp) / "rules.json", Path(tmp) / "answers.json"
            rules.write_text(json.dumps(dict(quiz_id="z", quiz_revision=1, rubric_version="v",
                                             questions=[numeric(expected="PRIVATE_MARKER")])), encoding="utf8")
            answers.write_text('{"q":"3"}', encoding="utf8")
            proc = subprocess.run([sys.executable, ge.__file__, rules, answers], capture_output=True)
            self.assertNotEqual(proc.returncode, 0)
            self.assertNotIn(b"PRIVATE_MARKER", proc.stdout + proc.stderr)

    def test_bad_rule_values_are_private(self):
        for params in (dict(unit_penalty=-2), dict(missing_unit_score=2), dict(expected="PRIVATE_MARKER"),
                       dict(abs_tol="PRIVATE_MARKER"), dict(rounding_mode="PRIVATE_MARKER", rounding_decimals=2)):
            q = numeric(**dict({"expected": 1, "unit": "m"}, **params))
            with self.subTest(params=params):
                with self.assertRaises(ge.GradingContractError) as exc:
                    ge.grade_question(q, "1")
                self.assertNotIn("PRIVATE_MARKER", str(exc.exception))
