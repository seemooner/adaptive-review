"""Comprehensive boundary tests for grade_engine.py (pure deterministic stdlib grader)."""
import json
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import grade_engine as ge  # noqa: E402
import migrate_progress as mig  # noqa: E402
from test_progress import sample  # noqa: E402
from validate_progress import validate  # noqa: E402


def _q(qid, qtype, points, rule=None, criteria=None):
    out = {"id": qid, "type": qtype, "points": points}
    if rule is not None:
        out["rule"] = rule
    if criteria is not None:
        out["criteria"] = criteria
    return out


class GradeEngineTests(unittest.TestCase):
    # ---- Single choice ----
    def test_single_choice_variants(self):
        q = _q("q1", "single_choice", 2, {"options": ["A", "B", "C"], "key": ["B"]})
        self.assertEqual(ge.grade_question(q, "B")["score"], 2)
        self.assertEqual(ge.grade_question(q, " b ")["score"], 2)
        self.assertEqual(ge.grade_question(q, ["B"])["score"], 2)
        self.assertEqual(ge.grade_question(q, '["B"]')["score"], 2)
        self.assertEqual(ge.grade_question(q, "Ｂ")["score"], 2)  # fullwidth
        wrong = ge.grade_question(q, "A")
        self.assertEqual(wrong["score"], 0)
        self.assertEqual(wrong["eval_source"], "deterministic")
        self.assertEqual(wrong["grading_status"], "verified")
        self.assertNotIn("B", wrong["public_feedback"])  # anti-spoiler default
        self.assertIn("B", ge.grade_question(q, "A", reveal_answer=True)["public_feedback"])
        self.assertEqual(ge.grade_question(q, "")["error_types"], ["knowledge_gap"])
        self.assertEqual(ge.grade_question(q, "Z")["outcome"], "unresolved")
        self.assertEqual(ge.grade_question(q, ["A", "B"])["outcome"], "unresolved")
        self.assertEqual(ge.grade_question(q, "[bad")["outcome"], "unresolved")

    # ---- True / False ----
    def test_true_false_synonyms_and_unresolved(self):
        qt = _q("tf1", "true_false", 1, {"key": True})
        qf = _q("tf2", "true_false", 1, {"key": False})
        for tok in ("true", "TRUE", "T", "1", "对", "正确", "是", "√", "✓", True):
            with self.subTest(tok=tok):
                self.assertEqual(ge.grade_question(qt, tok)["score"], 1)
                self.assertEqual(ge.grade_question(qf, tok)["score"], 0)
        for tok in ("false", "f", "0", "错", "错误", "否", "×", "✗", False):
            with self.subTest(tok=tok):
                self.assertEqual(ge.grade_question(qf, tok)["score"], 1)
        self.assertEqual(ge.grade_question(qt, "")["error_types"], ["knowledge_gap"])
        self.assertEqual(ge.grade_question(qt, "也许吧")["outcome"], "unresolved")
        self.assertEqual(ge.grade_question(qt, 123)["outcome"], "unresolved")

    # ---- Multiple choice ----
    def test_multiple_choice_all_or_nothing_and_partial(self):
        qa = _q("m1", "multiple_choice", 4, {"options": ["A", "B", "C", "D"], "key": ["A", "C"]})
        self.assertEqual(ge.grade_question(qa, "AC")["score"], 4)
        self.assertEqual(ge.grade_question(qa, "C, A")["score"], 4)
        self.assertEqual(ge.grade_question(qa, '["C","A"]')["score"], 4)
        self.assertEqual(ge.grade_question(qa, "A")["score"], 0)
        self.assertEqual(ge.grade_question(qa, "ACD")["score"], 0)
        self.assertEqual(ge.grade_question(qa, "A,A")["outcome"], "unresolved")
        self.assertEqual(ge.grade_question(qa, "A,Z")["outcome"], "unresolved")
        self.assertEqual(ge.grade_question(qa, "")["score"], 0)

        qp = _q(
            "m2",
            "multiple_choice",
            4,
            {"options": ["A", "B", "C", "D"], "key": ["A", "C"], "scoring_policy": "partial_no_wrong"},
        )
        r_part = ge.grade_question(qp, "A")
        self.assertEqual(r_part["score"], 2)
        self.assertEqual(r_part["error_types"], ["incomplete_recall"])
        self.assertNotIn("C", r_part["public_feedback"])
        self.assertEqual(ge.grade_question(qp, "A,B")["score"], 0)

        qpp = _q(
            "m3",
            "multiple_choice",
            5,
            {
                "options": ["A", "B", "C"],
                "key": ["A", "B"],
                "scoring_policy": "partial_no_wrong",
                "partial_points": 1.5,
            },
        )
        self.assertEqual(ge.grade_question(qpp, "B")["score"], 1.5)

    # ---- Fill blank ----
    def test_fill_blank_normalization_and_case_sensitivity(self):
        q = _q("f1", "fill_blank", 2, {"accepted": ["Newton's Second Law", "F = ma"]})
        self.assertEqual(ge.grade_question(q, "  f   =   MA  ")["score"], 2)
        self.assertEqual(ge.grade_question(q, "Ｆ＝ｍａ")["score"], 2)
        self.assertEqual(ge.grade_question(q, "newton's second law")["score"], 2)
        wrong = ge.grade_question(q, "F = mv")
        self.assertEqual(wrong["score"], 0)
        self.assertNotIn("Newton", wrong["public_feedback"])

        qs = _q("f2", "fill_blank", 2, {"accepted": ["NaCl"], "case_sensitive": True})
        self.assertEqual(ge.grade_question(qs, "NaCl")["score"], 2)
        self.assertEqual(ge.grade_question(qs, "nacl")["score"], 0)

        qf = _q("f3", "fill_blank", 1, {"accepted": ["a  b"], "normalize_whitespace": False})
        self.assertEqual(ge.grade_question(qf, "a  b")["score"], 1)
        self.assertEqual(ge.grade_question(qf, "a b")["score"], 0)

    # ---- Numeric Decimal precision & tolerances ----
    def test_numeric_decimal_exact_and_tolerances(self):
        q_exact = _q("n1", "numeric", 2, {"expected": "0.3"})
        self.assertEqual(ge.grade_question(q_exact, "0.30")["score"], 2)
        self.assertEqual(ge.grade_question(q_exact, "3e-1")["score"], 2)
        self.assertEqual(ge.grade_question(q_exact, "3×10^-1")["score"], 2)
        self.assertEqual(ge.grade_question(q_exact, "3/10")["score"], 2)
        self.assertEqual(ge.grade_question(q_exact, "30%")["score"], 2)
        self.assertEqual(ge.grade_question(q_exact, "0.3000000001")["score"], 0)

        q_abs = _q("n2", "numeric", 2, {"expected": "10.0", "abs_tol": "0.05"})
        self.assertEqual(ge.grade_question(q_abs, "10.05")["score"], 2)
        self.assertEqual(ge.grade_question(q_abs, "9.95")["score"], 2)
        self.assertEqual(ge.grade_question(q_abs, "10.051")["score"], 0)
        self.assertEqual(ge.grade_question(q_abs, "9.949")["score"], 0)

        q_rel = _q("n3", "numeric", 2, {"expected": "200", "rel_tol": "0.02"})
        self.assertEqual(ge.grade_question(q_rel, "204")["score"], 2)
        self.assertEqual(ge.grade_question(q_rel, "196")["score"], 2)
        self.assertEqual(ge.grade_question(q_rel, "204.1")["score"], 0)

        q_zero = _q("n4", "numeric", 2, {"expected": "0", "rel_tol": "0.05"})
        self.assertEqual(ge.grade_question(q_zero, "0")["score"], 2)
        self.assertEqual(ge.grade_question(q_zero, "-0.0")["score"], 2)
        self.assertEqual(ge.grade_question(q_zero, "0.001")["score"], 0)

        q_zero_abs = _q("n5", "numeric", 2, {"expected": "0", "abs_tol": "0.001", "rel_tol": "0.05"})
        self.assertEqual(ge.grade_question(q_zero_abs, "-0.001")["score"], 2)
        self.assertEqual(ge.grade_question(q_zero_abs, "0.002")["score"], 0)

        q_neg = _q("n6", "numeric", 2, {"expected": "-12.5"})
        self.assertEqual(ge.grade_question(q_neg, "－12.5")["score"], 2)  # fullwidth minus
        self.assertEqual(ge.grade_question(q_neg, "12.5")["score"], 0)

    def test_numeric_rounding_modes_and_order(self):
        q_up = _q(
            "r1", "numeric", 2,
            {"expected": "2.345", "rounding_decimals": 2, "rounding_mode": "ROUND_HALF_UP", "round_before_compare": True},
        )
        self.assertEqual(ge.grade_question(q_up, "2.35")["score"], 2)
        self.assertEqual(ge.grade_question(q_up, "2.34")["score"], 0)

        q_even = _q(
            "r2", "numeric", 2,
            {"expected": "2.345", "rounding_decimals": 2, "rounding_mode": "ROUND_HALF_EVEN", "round_before_compare": True},
        )
        self.assertEqual(ge.grade_question(q_even, "2.34")["score"], 2)
        self.assertEqual(ge.grade_question(q_even, "2.35")["score"], 0)

    # ---- SI Unit conversions across dimensions ----
    def test_si_unit_conversions(self):
        cases = [
            ("mass", "2 kg", "2000 g"),
            ("mass-mg", "1 g", "1000 mg"),
            ("mass-t", "1.5 t", "1500 kg"),
            ("len-cm", "1.2 m", "120 cm"),
            ("len-km", "2.5 km", "2500 m"),
            ("time-min", "2 min", "120 s"),
            ("time-h", "0.5 h", "30 min"),
            ("area", "1 m²", "10000 cm2"),
            ("vol", "2.5 L", "2500 mL"),
            ("vol-dm3", "1 dm³", "1000 cm³"),
            ("speed", "10 m/s", "36 km/h"),
            ("energy", "1 kWh", "3.6 MJ"),
            ("power", "2.5 kW", "2500 W"),
            ("pressure", "1 MPa", "1000 kPa"),
            ("freq", "1 GHz", "1000 MHz"),
            ("curr", "0.5 A", "500 mA"),
            ("volt", "1.2 kV", "1200 V"),
            ("res", "2.2 kΩ", "2200 ohm"),
            ("temp-ck", "25 ℃", "298.15 K"),
            ("temp-alt", "0 °C", "273.15 K"),
        ]
        for label, exp_str, act_str in cases:
            val, unit = exp_str.split()
            with self.subTest(label=label):
                q = _q(label, "calculation", 3, {"expected": val, "unit": unit})
                res = ge.grade_question(q, act_str)
                self.assertEqual(res["outcome"], "graded", res)
                self.assertEqual(res["score"], 3, f"{label}: {exp_str} vs {act_str} -> {res}")

    def test_unit_mismatch_missing_unit_and_unsupported_unit(self):
        q = _q("u1", "calculation", 5, {"expected": "2.5", "unit": "kg"})
        dim_err = ge.grade_question(q, "2.5 m")
        self.assertEqual(dim_err["outcome"], "graded")
        self.assertEqual(dim_err["score"], 0)
        self.assertEqual(dim_err["error_types"], ["unit_dimension_error"])

        no_unit = ge.grade_question(q, "2.5")
        self.assertEqual(no_unit["score"], 0)
        self.assertEqual(no_unit["error_types"], ["unit_dimension_error"])

        q_pen = _q("u2", "calculation", 5, {"expected": "2.5", "unit": "kg", "unit_penalty": 1})
        self.assertEqual(ge.grade_question(q_pen, "2.5")["score"], 4)
        self.assertEqual(ge.grade_question(q_pen, "2.5")["error_types"], ["unit_dimension_error"])
        self.assertEqual(ge.grade_question(q_pen, "3.0")["score"], 0)

        q_opt_unit = _q("u3", "calculation", 5, {"expected": "2.5", "unit": "kg", "require_unit": False})
        self.assertEqual(ge.grade_question(q_opt_unit, "2.5")["score"], 5)

        q_dimless = _q("u4", "numeric", 2, {"expected": "5"})
        self.assertEqual(ge.grade_question(q_dimless, "5 m")["error_types"], ["unit_dimension_error"])

        # Unsupported unit -> unresolved
        self.assertEqual(ge.grade_question(q, "2.5 lb")["outcome"], "unresolved")
        self.assertEqual(ge.grade_question(q, "2.5 lb")["unresolved_reason"], "unsupported_unit")
        q_bad_exp = _q("u5", "calculation", 2, {"expected": "10", "unit": "parsec"})
        self.assertEqual(ge.grade_question(q_bad_exp, "10 parsec")["unresolved_reason"], "unsupported_unit")

        # Ambiguous formula / manual semantic / division by zero -> unresolved
        self.assertEqual(ge.grade_question(q, "2x + 1")["outcome"], "unresolved")
        self.assertEqual(ge.grade_question(q, "1/0")["unresolved_reason"], "division_by_zero")
        self.assertEqual(ge.grade_question(q, "10 kg + 2 kg")["outcome"], "unresolved")
        qm = _q("u6", "calculation", 5, {"rule_type": "manual_or_semantic"})
        self.assertEqual(ge.grade_question(qm, "说明过程")["unresolved_reason"], "manual_or_semantic")

    # ---- Criteria dependency & carry-forward ----
    def test_criteria_dependency_and_carry_forward(self):
        q = _q(
            "c1",
            "calculation",
            6,
            criteria=[
                {"id": "step1", "points": 2, "type": "numeric", "rule": {"expected": "10", "unit": "m"}},
                {
                    "id": "step2",
                    "points": 4,
                    "type": "numeric",
                    "depends_on": ["step1"],
                    "carry_forward_error": True,
                    "rule": {"expected": "20", "unit": "m2"},
                    "carry_forward_rule": {"expected": "16", "unit": "m2"},
                },
            ],
        )
        # Both right -> 6
        self.assertEqual(ge.grade_question(q, {"step1": "10 m", "step2": "20 m²"})["score"], 6)
        # Step 1 wrong (8 m), step 2 consistent with carry-forward rule -> 0 + 4 = 4
        cf = ge.grade_question(q, {"step1": "8 m", "step2": "16 m²"})
        self.assertEqual(cf["score"], 4)
        self.assertTrue(cf["criterion_results"][1]["carry_forward_applied"])
        # Non-dict answer -> unresolved
        self.assertEqual(ge.grade_question(q, "10 m, 20 m²")["outcome"], "unresolved")

        # Without carry_forward_error, dependent criterion skipped when dep fails
        q_strict = _q(
            "c2",
            "calculation",
            6,
            criteria=[
                {"id": "step1", "points": 2, "type": "numeric", "rule": {"expected": "10"}},
                {"id": "step2", "points": 4, "type": "numeric", "depends_on": ["step1"], "rule": {"expected": "20"}},
            ],
        )
        st_res = ge.grade_question(q_strict, {"step1": "9", "step2": "20"})
        self.assertEqual(st_res["score"], 0)
        self.assertEqual(st_res["criterion_results"][1]["outcome"], "skipped_dependency")

    # ---- Contract errors ----
    def test_malformed_rubric_raises_contract_error(self):
        self.assertRaises(ge.GradingContractError, ge.validate_rubric, {})
        self.assertRaises(
            ge.GradingContractError,
            ge.validate_rubric,
            {"rubric_version": "r1", "quiz_id": "z", "quiz_revision": True, "questions": [_q("q", "numeric", 1, {"expected": "1"})]},
        )
        self.assertRaises(
            ge.GradingContractError,
            ge.validate_rubric,
            {"rubric_version": "r1", "quiz_id": "z", "quiz_revision": 1, "questions": [_q("q", "essay", 1, {"expected": "x"})]},
        )
        # Cyclic criteria
        cyc = {
            "rubric_version": "r1",
            "quiz_id": "z",
            "quiz_revision": 1,
            "questions": [
                _q(
                    "q",
                    "calculation",
                    4,
                    criteria=[
                        {"id": "a", "points": 2, "depends_on": ["b"], "rule": {"expected": "1"}},
                        {"id": "b", "points": 2, "depends_on": ["a"], "rule": {"expected": "2"}},
                    ],
                )
            ],
        }
        self.assertRaises(ge.GradingContractError, ge.validate_rubric, cyc)
        # Criteria exceeding question points
        over = deepcopy(cyc)
        over["questions"][0]["criteria"][0]["depends_on"] = []
        over["questions"][0]["criteria"][1]["depends_on"] = []
        over["questions"][0]["criteria"][0]["points"] = 3
        self.assertRaises(ge.GradingContractError, ge.validate_rubric, over)

    # ---- Quiz aggregation, determinism, CLI, and 1.3 revision integration ----
    def test_quiz_aggregation_pending_blocks_final_total_and_determinism(self):
        rubric = {
            "rubric_version": "rb-2026-1",
            "quiz_id": "z",
            "quiz_revision": 1,
            "questions": [
                _q("q1", "single_choice", 2, {"options": ["A", "B"], "key": ["A"]}),
                _q("q2", "calculation", 3, {"expected": "1.5", "unit": "kg"}),
                _q("q3", "calculation", 5, {"rule_type": "manual_or_semantic"}),
            ],
        }
        subs = {"q1": "A", "q2": "1500 g", "q3": "文字推理"}
        r1 = ge.grade_quiz(rubric, subs)
        r2 = ge.grade_quiz(rubric, subs)
        self.assertEqual(json.dumps(r1, sort_keys=True), json.dumps(r2, sort_keys=True))
        self.assertEqual(r1["confirmed_score"], 5)
        self.assertEqual(r1["confirmed_max_score"], 5)
        self.assertEqual(r1["pending_review_points"], 5)
        self.assertEqual(r1["total_max_score"], 10)
        self.assertIsNone(r1["final_total_score"])  # never report final total when pending > 0
        self.assertEqual(r1["unresolved_question_ids"], ["q3"])

        # Complete grading yields final_total_score
        rubric_full = deepcopy(rubric)
        rubric_full["questions"].pop()
        rf = ge.grade_quiz(rubric_full, {"q1": "A", "q2": "1500 g"})
        self.assertEqual(rf["final_total_score"], 5)
        self.assertEqual(rf["coverage_rate"], 1.0)

        # CLI smoke test + refuse overwrite
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            rp, sp, op = t / "r.json", t / "s.json", t / "o.json"
            rp.write_text(json.dumps(rubric_full, ensure_ascii=False), encoding="utf-8")
            sp.write_text(json.dumps({"q1": "A", "q2": "1500 g"}, ensure_ascii=False), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts/grade_engine.py"), str(rp), str(sp), "--out", str(op)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(op.read_text(encoding="utf-8"))["final_total_score"], 5)
            proc2 = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts/grade_engine.py"), str(rp), str(sp), "--out", str(op)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertNotEqual(proc2.returncode, 0)

    def test_build_grading_revision_integrates_with_schema_1_3(self):
        d13 = mig.migrate_1_2_to_1_3(sample())
        d13["quiz"].update(state="graded", current_round=1, submission_id="sub-1", rubric_version="rb-v1")
        d13["attempts"][0].update(
            status="submitted",
            original_answer="1000 g",
            score=0,
            max_score=1,
            grading_basis="official_rubric",
            eval_source="model_single",
            grading_status="provisional",
            submitted_at="2026-10-01T01:00:00Z",
        )
        r0 = {
            "revision_id": "rev-0",
            "attempt_id": "a",
            "supersedes": None,
            "rubric_version": "rb-v1",
            "grading_basis": "official_rubric",
            "eval_source": "model_single",
            "grading_status": "provisional",
            "score": 0,
            "max_score": 1,
            "reason": "初评暂分",
            "recorded_at": "2026-10-01T01:05:00Z",
        }
        q_rubric = _q("q", "calculation", 1, {"expected": "1", "unit": "kg"})
        res = ge.grade_question(q_rubric, d13["attempts"][0]["original_answer"])
        r1 = ge.build_grading_revision(
            d13["attempts"][0],
            res,
            revision_id="rev-1",
            supersedes="rev-0",
            rubric_version="rb-v1",
            recorded_at="2026-10-01T01:10:00Z",
        )
        d13["grading_revisions"] = [r0, r1]
        d13["attempts"][0].update(score=r1["score"], eval_source=r1["eval_source"], grading_status=r1["grading_status"])
        d13["topics"][0].update(mastery="proficient", evidence_attempt_ids=["a"])
        validate(d13)

        # Cannot build revision from unresolved result
        unresolved = ge.grade_question(q_rubric, "2x")
        self.assertRaises(
            ge.GradingContractError,
            ge.build_grading_revision,
            d13["attempts"][0],
            unresolved,
            revision_id="rev-bad",
            supersedes="rev-1",
            rubric_version="rb-v1",
            recorded_at="2026-10-01T01:15:00Z",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
