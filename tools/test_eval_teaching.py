"""Unit tests for offline teaching evals and rule matrix validator."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import eval_teaching  # noqa: E402


class EvalTeachingTests(unittest.TestCase):
    def test_repo_evals_and_matrix_valid(self):
        msg = eval_teaching.validate_evals(
            ROOT / "tools" / "synthetic-evals.json",
            ROOT / "docs" / "rule-matrix.md",
        )
        self.assertIn("OK:", msg)

    def test_rejects_missing_category_and_empty_failure_conditions(self):
        base = json.loads((ROOT / "tools" / "synthetic-evals.json").read_text(encoding="utf-8"))
        matrix = ROOT / "docs" / "rule-matrix.md"
        with tempfile.TemporaryDirectory() as tmp:
            bad_cat = Path(tmp) / "bad_cat.json"
            d1 = dict(base, cases=[c for c in base["cases"] if c["category"] != "stop_training"])
            bad_cat.write_text(json.dumps(d1, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "stop_training"):
                eval_teaching.validate_evals(bad_cat, matrix)

            bad_fail = Path(tmp) / "bad_fail.json"
            d2 = json.loads(json.dumps(base))
            d2["cases"][0]["failure_conditions"] = []
            bad_fail.write_text(json.dumps(d2, ensure_ascii=False), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "failure_conditions"):
                eval_teaching.validate_evals(bad_fail, matrix)

    def test_live_requires_explicit_confirmation(self):
        rc = eval_teaching.main(["--live"])
        self.assertEqual(rc, 1)
        rc_ok = eval_teaching.main(["--live", "--confirm-paid-eval"])
        self.assertEqual(rc_ok, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
