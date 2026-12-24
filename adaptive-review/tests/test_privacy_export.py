"""Tests for Stage 05 position-only privacy/leak scanning and safe export."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import export_progress as ep  # noqa: E402
from test_progress import sample  # noqa: E402
from validate_progress import save  # noqa: E402


class PrivacyExportTests(unittest.TestCase):
    def test_scan_reports_locations_without_echoing_pii(self):
        d = sample()
        d["quiz"]["state"] = "draft"
        d["quiz"]["current_round"] = 1
        secret_email = "student.alpha@example.edu"
        secret_phone = "13800138000"
        secret_sid = "2026123456"
        d["attempts"][0]["original_answer"] = f"联系 {secret_email} {secret_phone}"
        d["quick_notes"] = [f"学号：{secret_sid}", "参考答案是 B"]

        findings = ep.scan_privacy_and_leaks(d)
        cats = {(f["path"], f["category"]) for f in findings}
        self.assertIn(("attempts[0].original_answer", "email"), cats)
        self.assertIn(("attempts[0].original_answer", "phone"), cats)
        self.assertIn(("quick_notes[0]", "student_id_label"), cats)
        self.assertIn(("quick_notes[1]", "possible_answer_leak"), cats)

        rendered = ep._format_findings(findings)
        for secret in (secret_email, secret_phone, secret_sid):
            self.assertNotIn(secret, rendered)

    def test_no_false_positives_on_math_or_metadata(self):
        d = sample()
        d["quiz"].update(state="graded", current_round=1, submission_id="202612240001")
        d["meta"]["updated_at"] = "2026-12-24T09:00:00Z"
        d["attempts"][0].update(
            status="submitted",
            score=1,
            max_score=1,
            grading_basis="simulated_rubric",
            submitted_at="2026-12-24T09:00:00Z",
            original_answer="100×4=400元，20261224，12345678",
        )
        self.assertEqual(ep.scan_privacy_and_leaks(d), [])

    def test_cli_scan_only_and_reviewed_gate(self):
        d = sample()
        secret_email = "private.user@example.org"
        d["quick_notes"] = [f"mail {secret_email}"]
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in.json"
            out = Path(tmp) / "out.json"
            save(d, src)
            script = str(ROOT / "scripts/export_progress.py")

            p_scan = subprocess.run(
                [sys.executable, "-B", script, str(src), "--scan-only"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_scan.returncode, 0, p_scan.stderr)
            self.assertIn("quick_notes[0] [email]", p_scan.stdout)
            self.assertNotIn(secret_email, p_scan.stdout + p_scan.stderr)
            self.assertFalse(out.exists())

            p_block = subprocess.run(
                [sys.executable, "-B", script, str(src), str(out)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertNotEqual(p_block.returncode, 0)
            self.assertFalse(out.exists())

            p_ok = subprocess.run(
                [sys.executable, "-B", script, str(src), str(out), "--reviewed"],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(p_ok.returncode, 0, p_ok.stderr)
            self.assertTrue(out.is_file())
            self.assertNotIn(secret_email, p_ok.stdout + p_ok.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
